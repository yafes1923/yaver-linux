"""Bozulan yerel kayıt dosyasını silmeden kenara alır ve Yaver'in açılmasını sağlar.

Yalnız SQLite'ın "bu dosya bozuk" (SQLITE_CORRUPT) ve "bu dosya veritabanı değil" (SQLITE_NOTADB) hataları
kurtarılır; açılışta sayfalar da denetlenir, çünkü yalnız veri sayfası bozuk dosya sorunsuz açılıp ilk okumada düşer.
Kilit, dolu disk, izin ve sembolik bağlantı hatalarında dosyaya dokunulmaz, hata olduğu gibi yükselir.

Yalnız dizinler bozuksa (dizin, tablonun kopyasıdır) bütün satırlar yeni dosyaya taşınır ve dizinler yeniden kurulur;
hiçbir bilgi kaybolmadığı için koruma da sıfırlanmaz.

Kayda erişen her bağlantı (`connect`, `connect_readonly`, `LiveConnection`) işlem süresince `.<dosya>.kurtarma` üzerinde paylaşımlı kilit
tutar, kurtarma ise tek başına kilit ister. Böylece başka bir Yaver süreci dosya değişirken eskisine yazamaz; sonraki
işleminde yeni dosyaya geçer. Kurtarma, dosyalara dokunmadan önce kilit dosyasına ne yapacağını yazar ve bitince siler.
Süreç arada ölürse kilidi alan ilk bağlantı bu yazıyı görür ve yarım kalan işi geri alır.

Yeni dosyada `yaver_recovery` tablosu bulunur: kayıp bilginin bir korumayı sessizce gevşetmemesi için
(yetki, bütçe, öğrenme) ilgili kayıt sınıfı `recovered_at()` ile bunu sorar.
"""
from __future__ import annotations

from contextlib import closing, contextmanager
from datetime import datetime
import errno
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
import threading
import time
from typing import Any, Callable, Iterator, NamedTuple, TypeVar

T = TypeVar("T")
BACKUP_MARK = ".bozuk-"
_CORRUPT_CODES = frozenset((sqlite3.SQLITE_CORRUPT, sqlite3.SQLITE_NOTADB))
# Dolu disk, kilit, G/Ç ve izin hataları satırların okunamadığını göstermez.
_TEMPORARY_CODES = frozenset((sqlite3.SQLITE_FULL, sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED, sqlite3.SQLITE_IOERR,
                              sqlite3.SQLITE_READONLY, sqlite3.SQLITE_CANTOPEN, sqlite3.SQLITE_NOMEM, sqlite3.SQLITE_PERM))
_TABLE_CHECK_LINES = 100  # SQLite'ın tek tablo denetimindeki sınırı
_SIDECARS = ("-shm", "-wal", "-journal")  # taşıma sırası: günlük yerindeyken dizin dosyası (-shm) ondan yeniden kurulabilir
_MARKER_SQL = """
CREATE TABLE IF NOT EXISTS yaver_recovery (
    recovered_at REAL NOT NULL,
    backup_name TEXT NOT NULL,
    label_tr TEXT NOT NULL,
    note_tr TEXT NOT NULL DEFAULT '',
    announced INTEGER NOT NULL DEFAULT 0,
    acknowledged INTEGER NOT NULL DEFAULT 0
)
"""


# quick_check'in kısıt ihlali veya "never used" satırları zararsızdır. Boş sayfa listesi (freelist) bozuksa kayıtlar
# okunur ama yeni sayfa isteyen yazmalar hata verir; satırlar taşınır.
_BROKEN_PAGE_RE = re.compile(r"(?:^|\n)Tree (\d+)|malformed|(?i:freelist)")
_MAX_CHECK_LINES = 2000
_FTS_DERIVED = ("_data", "_idx", "_docsize")  # FTS5'in `_content` tablosundan yeniden kurulabilen parçaları
_REBUILT_TR = "Yalnız arama dizini bozuktu; kayıtların tamamı kurtarıldı."
_EMPTY_FILE_GRACE_S = 10.0  # yeni kaydı o anda oluşturan başka bir süreç dosyayı kısa süre boş bırakır


_LOCK_WAIT_S = 10.0  # kurtarma milisaniyelerle saniyeler arası sürer; bundan uzun tutulan kilit takılmış bir süreçtir
_recovering: dict[str, int] = {}  # tek başına kilidi tutan iş parçacığı; kendi açtığı bağlantılar kilit beklemez


def _lock_path(path: Path) -> Path:
    return path.parent / f".{path.name}.kurtarma"


def _open_lock(path: Path) -> int:
    try:
        return os.open(_lock_path(path), os.O_CREAT | os.O_RDWR | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    except OSError as exc:
        if exc.errno == errno.ELOOP:
            raise OSError(errno.ELOOP, "Kilit dosyasının yerinde sembolik bağlantı var; onu kaldırıp yeniden deneyin.",
                          str(_lock_path(path))) from None
        raise


def _wait_lock(fd: int, kind: int, timeout: float) -> None:
    until = time.monotonic() + timeout
    while True:
        try:
            return fcntl.flock(fd, kind | fcntl.LOCK_NB)
        except BlockingIOError:
            if time.monotonic() >= until:
                error = sqlite3.OperationalError("Kayıt dosyası başka bir Yaver süreci tarafından kullanılıyor.")
                error.sqlite_errorcode, error.sqlite_errorname = sqlite3.SQLITE_BUSY, "SQLITE_BUSY"
                raise error from None
            time.sleep(0.01)


class _Use:
    """Kaydın kullanımda olduğunu bildiren paylaşımlı kilit."""

    def __init__(self, path: Path) -> None:
        self._path, self._fd, self.held = Path(path), -1, False

    def acquire(self, wait: float | None = None) -> None:
        if self.held or _recovering.get(str(self._path.absolute())) == threading.get_ident():
            return
        if self._fd < 0:
            try:
                self._fd = _open_lock(self._path)
            except OSError as exc:
                # Kilit dosyası oluşturulamayan yerde kurtarma da yapılamaz; kayıt eskisi gibi kullanılır.
                if exc.errno in (errno.ENOSPC, errno.EDQUOT, errno.EROFS, errno.EACCES, errno.ENOENT):
                    return
                raise
        for _ in range(3):
            _wait_lock(self._fd, fcntl.LOCK_SH, _LOCK_WAIT_S if wait is None else wait)
            if os.fstat(self._fd).st_size == 0:
                break
            fcntl.flock(self._fd, fcntl.LOCK_UN)
            with _only_user(self._path):  # girişte yarım kalan kurtarmayı geri alır
                pass
        else:
            fcntl.flock(self._fd, fcntl.LOCK_UN)
            raise sqlite3.OperationalError("Yarım kalan kayıt kurtarması geri alınamadı.")
        self.held = True

    def release(self) -> None:
        if self.held:
            self.held = False
            fcntl.flock(self._fd, fcntl.LOCK_UN)

    def close(self) -> None:
        self.held = False
        if self._fd >= 0:
            fd, self._fd = self._fd, -1
            os.close(fd)

    __del__ = close


@contextmanager
def _only_user(path: Path) -> Iterator[int]:
    """Kurtarma süresince kaydı başka hiçbir bağlantı kullanamaz. Blok, kilit dosyasını alır."""
    key = str(path.absolute())
    fd = _open_lock(path)
    try:
        _wait_lock(fd, fcntl.LOCK_EX, _LOCK_WAIT_S)
        _recovering[key] = threading.get_ident()
        try:
            _undo_interrupted(path, fd)
            yield fd
        finally:
            del _recovering[key]
    finally:
        os.close(fd)


def _keep_wal_on_close(conn: sqlite3.Connection, keep: bool) -> None:
    # SQLite son bağlantı kapanırken yazma günlüğünü adına göre siler; dosya değiştiyse bu, yeni kaydın günlüğüdür.
    conn.setconfig(sqlite3.SQLITE_DBCONFIG_NO_CKPT_ON_CLOSE, keep)


class _SharedConnection(sqlite3.Connection):
    """Kısa ömürlü bağlantı: kapanana kadar kaydı kullanımda gösterir."""

    _use: _Use | None = None

    def close(self) -> None:
        use, self._use = self._use, None
        try:
            if use is not None:
                _keep_wal_on_close(self, False)
            super().close()
        finally:
            if use is not None:
                use.close()


def connect(path: Path | str, *, timeout: float = 5.0, **options: Any) -> sqlite3.Connection:
    """`sqlite3.connect` yerine: bağlantı açıkken başka bir süreç bu kaydı kurtarıp dosyayı değiştiremez."""
    use = _Use(Path(path))
    use.acquire()
    try:
        conn = sqlite3.connect(str(path), timeout=timeout, factory=_SharedConnection, **options)
        _keep_wal_on_close(conn, True)
    except BaseException:
        use.close()
        raise
    conn._use = use
    return conn


def connect_readonly(path: Path | str, *, timeout: float = 2.0) -> sqlite3.Connection:
    """Salt okuyan bağlantı. O da kilit alır: kurtarmaya denk gelen bir okuyucunun bıraktığı yan dosyalar yeni kaydı bozar.

    `closing(...)` ile kullanılmalı; `with` bloğu tek başına bağlantıyı kapatmaz ve kilit tutulmaya devam eder."""
    path = Path(path)
    use = _Use(path)
    try:
        use.acquire(timeout)
        conn = sqlite3.connect(path.absolute().as_uri() + "?mode=ro", uri=True, timeout=timeout, factory=_SharedConnection)
    except OSError as exc:
        use.close()
        raise sqlite3.OperationalError(f"Kayıt açılamadı: {exc.strerror}") from exc
    except BaseException:
        use.close()
        raise
    conn._use = use
    return conn


class LiveConnection:
    """Yaver açık kaldıkça açık duran bağlantı; `sqlite3.Connection` gibi kullanılır.

    Kilidi yalnız işlem süresince tutar. Başka bir süreç kaydı bu arada yenilediyse sonraki işlemden önce yeni
    dosyaya bağlanır; eski dosyaya yazılıp kaybolan kayıt olmaz."""

    def __init__(self, path: Path | str, setup: Callable[[sqlite3.Connection], None], **options: Any) -> None:
        self._path, self._setup, self._options = Path(path), setup, options
        self._guard, self._blocks, self._use = threading.RLock(), 0, _Use(self._path)
        self._conn: sqlite3.Connection | None = None
        self._file: tuple[int, int] | None = None
        with self.held():
            pass

    def _follow(self) -> None:
        try:
            info = os.stat(self._path)
        except FileNotFoundError:
            if self._conn is not None:
                return  # kayıt silinmiş; açık bağlantı eskisi gibi sürer
        else:
            if self._conn is not None and self._file == (info.st_dev, info.st_ino):
                return
        fresh = sqlite3.connect(str(self._path), **self._options)
        try:
            _keep_wal_on_close(fresh, True)
            self._setup(fresh)
            info = os.stat(self._path)
        except BaseException:
            fresh.close()
            raise
        # Eski bağlantı burada bırakılır; okunmakta olan bir sonucu varsa o bitince, günlüğe dokunmadan kapanır.
        self._conn, self._file = fresh, (info.st_dev, info.st_ino)

    def _begin(self) -> None:
        with self._guard:
            if self._conn is None and self._file is not None:
                raise sqlite3.ProgrammingError("Cannot operate on a closed database.")
            self._use.acquire()
            try:
                if self._blocks == 0 and not (self._conn is not None and self._conn.in_transaction):
                    self._follow()
            except BaseException:
                self._let_go()
                raise
            self._blocks += 1

    def _end(self) -> None:
        with self._guard:
            self._blocks -= 1
            self._let_go()

    def _let_go(self) -> None:
        if self._blocks == 0 and not (self._conn is not None and self._conn.in_transaction):
            self._use.release()

    @contextmanager
    def held(self) -> Iterator[sqlite3.Connection]:
        """Blok süresince dosya değiştirilemez; blok asıl bağlantıyı alır."""
        self._begin()
        try:
            yield self._conn
        finally:
            self._end()

    def execute(self, *args: Any) -> sqlite3.Cursor:
        with self.held() as conn:
            began = not conn.in_transaction
            try:
                return conn.execute(*args)
            except BaseException:
                if began and conn.in_transaction:
                    conn.rollback()  # tek sorgunun başlattığı işlem, sorgu başarısız olunca açık kalıp kilidi tutmasın
                raise

    def executemany(self, *args: Any) -> sqlite3.Cursor:
        with self.held() as conn:
            return conn.executemany(*args)

    def executescript(self, *args: Any) -> sqlite3.Cursor:
        with self.held() as conn:
            return conn.executescript(*args)

    def backup(self, target: sqlite3.Connection, **options: Any) -> None:
        with self.held() as conn:
            conn.backup(target, **options)

    def commit(self) -> None:
        with self.held() as conn:
            conn.commit()

    def rollback(self) -> None:
        with self.held() as conn:
            conn.rollback()

    @property
    def in_transaction(self) -> bool:
        return self._conn is not None and self._conn.in_transaction

    @property
    def total_changes(self) -> int:
        with self.held() as conn:
            return conn.total_changes

    def __enter__(self) -> LiveConnection:
        self._begin()
        return self

    def __exit__(self, *exc: Any) -> bool:
        try:
            return bool(self._conn.__exit__(*exc)) if self._conn is not None else False
        finally:
            self._end()

    def close(self) -> None:
        with self._guard:
            conn, self._conn = self._conn, None
            if conn is None:
                return
            try:
                self._use.acquire()
                info = os.stat(self._path)
                if self._file == (info.st_dev, info.st_ino):
                    _keep_wal_on_close(conn, False)
            except (OSError, sqlite3.Error):
                pass  # günlük yerinde kalır; sonraki açılış onu işler
            try:
                conn.close()
            finally:
                self._use.close()


def ensure_private_file(path: Path) -> os.stat_result:
    """Dosya yoksa 0600 izniyle oluşturur, bilgisini döner; var olan kaydı açmaz.

    Bir süreç SQLite dosyasını ayrıca açıp kapatırsa o dosyadaki bütün POSIX kilitleri düşer ve başka bir süreç
    yazma günlüğünü kullanımdayken silebilir."""
    try:
        os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600))
    except FileExistsError:
        pass
    info = os.lstat(path)
    if stat.S_ISLNK(info.st_mode):
        raise OSError(errno.ELOOP, "Kayıt dosyası sembolik bağlantı olamaz.", str(path))
    return info


class Damage(NamedTuple):
    cause: sqlite3.DatabaseError
    only_indexes: bool = False


def is_corruption(exc: BaseException) -> bool:
    code = getattr(exc, "sqlite_errorcode", None)
    return isinstance(exc, sqlite3.DatabaseError) and code is not None and (code & 0xFF) in _CORRUPT_CODES


def open_or_recover(path: Path, opener: Callable[[], T], label_tr: str, note_tr: str = "") -> T:
    """`opener` dosyayı açıp şemasını kurar; dosya bozuksa kenara alınır ve `opener` yeni dosyayla çağrılır.

    `note_tr`: kurtarma bildiriminde kullanıcıya söylenecek sonuç (örneğin neyin kapalı başladığı).
    """
    path = Path(path)
    damage = _seen_damage(path)
    if damage is None:
        try:
            return opener()
        except sqlite3.DatabaseError as exc:
            if not is_corruption(exc):
                raise
    try:
        with _only_user(path) as lock:
            return _recover(path, opener, label_tr, note_tr, lock)
    except sqlite3.OperationalError as exc:
        if damage is None or not damage.only_indexes or (exc.sqlite_errorcode or 0) & 0xFF != sqlite3.SQLITE_BUSY:
            raise
        # Kaydı uzun süredir kullanan başka bir süreç var. Kayıtlar okunabiliyor, dizin sonraki açılışta kurulur.
        return opener()


def _seen_damage(path: Path) -> Damage | None:
    if not path.parent.is_dir() or not path.exists():
        return None
    use = _Use(path)
    try:
        use.acquire()
        return _damage(path)
    finally:
        use.close()


def _recover(path: Path, opener: Callable[[], T], label_tr: str, note_tr: str, lock: int) -> T:
    damage = _damage(path)
    if damage is None:
        try:
            return opener()  # başka bir Yaver süreci bu arada kurtarmış olabilir
        except sqlite3.DatabaseError as exc:
            if not is_corruption(exc):
                raise
            damage = Damage(exc)
    try:
        _set_aside(path, label_tr, note_tr, damage, lock)
    except (sqlite3.Error, OSError):
        _undo_interrupted(path, lock)
        if not damage.only_indexes:
            raise
        # Kayıtlar okunabiliyor: dosya olduğu gibi kullanılır, dizin sonraki açılışta yeniden kurulur.
    return opener()


def _plain_own_file(path: Path) -> os.stat_result | None:
    try:
        info = path.lstat()
    except OSError:
        return None
    return info if stat.S_ISREG(info.st_mode) and info.st_uid == os.getuid() else None


def _damage(path: Path) -> Damage | None:
    """Dosya bozuksa nedeni. Emin olunamayan durumda None döner ve kararı `opener` verir."""
    info = _plain_own_file(path)
    if info is None or info.st_nlink != 1:
        return None
    if info.st_size == 0:
        # Boş dosyayı SQLite sessizce yeni kayıt sayar ve yanındaki yazma günlüğünü siler.
        old = abs(time.time() - info.st_mtime) > _EMPTY_FILE_GRACE_S  # saat değiştiyse tarih gelecekte olabilir
        return Damage(sqlite3.DatabaseError("Kayıt dosyası boş.")) if old else None
    try:
        with closing(sqlite3.connect(path.absolute().as_uri() + "?mode=rw", uri=True, timeout=0.5)) as conn:
            lines, complete = _check_lines(conn)
            broken = [m for line in lines for m in _BROKEN_PAGE_RE.finditer(line)]
            if not broken:
                return None
            derived = _derived_roots(conn)
    except sqlite3.DatabaseError as exc:
        return Damage(exc) if is_corruption(exc) else None
    only_indexes = complete and all(m[1] is None or int(m[1]) in derived for m in broken)
    return Damage(sqlite3.DatabaseError(f"Kayıt dosyasının sayfaları bozuk: {lines[0][:200]}"), only_indexes)


def _line_count(lines: list[str]) -> int:
    return sum(line.count("\n") + 1 for line in lines)  # SQLite birçok hatayı tek satırlık sonuçta birleştirir


def _check_lines(conn: sqlite3.Connection) -> tuple[list[str], bool]:
    """Denetimin satırları ve bütün veri tablolarının sonuna kadar denetlenip denetlenmediği."""
    try:
        lines = [str(row[0]) for row in conn.execute(f"PRAGMA quick_check({_MAX_CHECK_LINES})")]
        if _line_count(lines) < _MAX_CHECK_LINES:
            return lines, True
        # Liste kesildi. SQLite "never used" satırlarını en son, bütün ağaçları gezdikten sonra yazar: liste onlarla bittiyse
        # tablolar arası çakışmalara da bakılmıştır. Satır düzeyi için tablolara ayrıca tek tek bakılır.
        complete = lines[-1].rstrip().endswith("never used")
        tables = conn.execute("PRAGMA main.table_list").fetchall()
    except sqlite3.DatabaseError as exc:
        if not is_corruption(exc):
            raise
        # Arama dizini açılamayacak kadar bozuksa bütün denetim durur; veri tablolarına tek tek bakılır.
        tables = conn.execute("PRAGMA main.table_list").fetchall()
        if not any(row[2] == "virtual" for row in tables):
            raise
        lines, complete = [f"malformed: {exc}"], True
    for name, kind in ((row[1], row[2]) for row in tables):
        if (kind == "table" and name != "sqlite_schema") or (kind == "shadow" and not name.endswith(_FTS_DERIVED)):
            found = [str(row[0]) for row in conn.execute(f"PRAGMA quick_check({_quoted(name)})")]
            complete = complete and _line_count(found) < _TABLE_CHECK_LINES
            lines += found
    return lines, complete


def _derived_roots(conn: sqlite3.Connection) -> set[int]:
    """Tablolardan yeniden üretilebilen ağaçların kök sayfaları."""
    shadow = {row[1] for row in conn.execute("PRAGMA table_list") if row[2] == "shadow"}
    return {root for kind, name, root in conn.execute("SELECT type, name, rootpage FROM sqlite_master WHERE rootpage > 0")
            if kind == "index" or (name in shadow and name.endswith(_FTS_DERIVED))}


def _quoted(name: str) -> str:
    return '"' + name.replace('"', '""') + '"'


def _copy_rows(conn: sqlite3.Connection, source: str, target: str, columns: list[str], *, rowid: bool) -> None:
    into = ", ".join([*(["rowid"] if rowid else []), *map(_quoted, columns)])
    # Sütunlar tek tek yazılır: "SELECT *" SQLite'a bozuk dizini sayfa sayfa kopyalatabilir.
    conn.execute(f"INSERT INTO main.{_quoted(target)}({into}) SELECT {into} FROM eski.{_quoted(source)} NOT INDEXED")


def _rebuild(path: Path, fresh: Path) -> bool:
    """Bütün satırları yeni dosyaya taşıyıp dizinleri kurar. Tek bir satır bile okunamazsa False döner; geçici hata yükselir."""
    try:
        with closing(sqlite3.connect(str(fresh), isolation_level=None)) as conn:
            conn.execute("ATTACH DATABASE ? AS eski", (str(path),))
            for pragma in ("user_version", "application_id"):
                conn.execute(f"PRAGMA main.{pragma} = {int(conn.execute(f'PRAGMA eski.{pragma}').fetchone()[0])}")
            kinds = {row[1]: (row[2], bool(row[4])) for row in conn.execute("PRAGMA eski.table_list")}
            schema = conn.execute("SELECT type, name, sql FROM eski.sqlite_master WHERE sql IS NOT NULL ORDER BY rowid").fetchall()
            conn.execute("BEGIN IMMEDIATE")
            for kind, name, sql in schema:
                if kind != "table" or name.startswith("sqlite_") or kinds[name][0] == "shadow":
                    continue
                conn.execute(sql)
                info = conn.execute(f"PRAGMA main.table_xinfo({_quoted(name)})").fetchall()
                if kinds[name][0] == "virtual":
                    if not re.search(r"(?i)\busing\s+fts5\b", sql) or f"{name}_content" not in kinds:
                        return False
                    columns = [row[1] for row in info if row[6] == 0]
                    into, stored = ", ".join(map(_quoted, columns)), ", ".join(f"c{i}" for i in range(len(columns)))
                    conn.execute(f"INSERT INTO main.{_quoted(name)}(rowid, {into}) SELECT id, {stored} "
                                 f"FROM eski.{_quoted(name + '_content')} NOT INDEXED")
                    continue
                columns = [row[1] for row in info if row[6] == 0]
                own_rowid = not kinds[name][1] and "rowid" not in {c.casefold() for c in columns}
                _copy_rows(conn, name, name, columns, rowid=own_rowid)
            if "sqlite_sequence" in kinds:
                conn.execute("DELETE FROM main.sqlite_sequence")
                conn.execute("INSERT INTO main.sqlite_sequence(name, seq) SELECT name, seq FROM eski.sqlite_sequence")
            for wanted in ("index", "trigger", "view"):
                for kind, _name, sql in schema:
                    if kind == wanted:
                        conn.execute(sql)
            conn.execute("COMMIT")
            return conn.execute("PRAGMA main.quick_check(1)").fetchone()[0] == "ok"
    except sqlite3.Error as exc:
        if (getattr(exc, "sqlite_errorcode", None) or 0) & 0xFF in _TEMPORARY_CODES:
            raise
        return False


def _write_plan(lock: int, plan: dict[str, Any] | None) -> None:
    os.ftruncate(lock, 0)
    if plan is not None:
        data = json.dumps(plan).encode()
        if os.pwrite(lock, data, 0) != len(data):
            raise OSError(errno.ENOSPC, "Kurtarma planı kilit dosyasına yazılamadı.")
    os.fsync(lock)


def _has_content(path: Path) -> bool:
    try:
        return path.lstat().st_size > 0
    except FileNotFoundError:
        return False


def _undo_interrupted(path: Path, lock: int) -> None:
    """Yarım kalan kurtarmayı geri alır; bittiyse yalnız yazıyı siler. Hiçbir kayıt içeriği silinmez."""
    if os.fstat(lock).st_size == 0:
        return
    try:
        plan = json.loads(os.pread(lock, 4096, 0))
        name, fresh = str(plan["yedek"]), int(plan["yeni"])
        if "/" in name or "\0" in name or len(os.fsencode(name)) > 240:
            raise ValueError(name)
    except (ValueError, KeyError, TypeError, OverflowError, RecursionError):
        name, fresh = "", 0  # yazı tamamlanmadan ölmüş: henüz hiçbir dosyaya dokunulmamıştı
    info = _plain_own_file(path)
    if name.startswith(path.name + BACKUP_MARK) and info is not None and info.st_ino != fresh:
        backup = path.with_name(name)
        moved = {s: Path(f"{backup}{s}") for s in _SIDECARS if os.path.lexists(f"{backup}{s}")}
        if any(s != "-shm" and _has_content(Path(f"{path}{s}")) for s in moved):
            # Kilit almayan biri araya girip yazmış: eski günlük, kaydıyla birlikte yedekte kalır. Asıl kayıt yeni bir
            # dosyaya geçer ki açık bağlantılar yedeğin günlüğüne yazmayı bırakıp onu izlesin.
            copy = path.with_name(f".{path.name}.yeni")
            copy.unlink(missing_ok=True)
            shutil.copy2(path, copy, follow_symlinks=False)
            _sync(copy)
            if not os.path.lexists(backup):
                os.link(path, backup, follow_symlinks=False)
            os.replace(copy, path)
        else:
            # Salt okuyan bir bağlantı bu arada boş bir günlük ve ona ait bir dizin dosyası bırakmış olabilir.
            if "-wal" in moved and "-shm" not in moved:
                Path(f"{path}-shm").unlink(missing_ok=True)
            for suffix in reversed(_SIDECARS):
                if suffix in moved:
                    os.replace(moved[suffix], f"{path}{suffix}")
            backup.unlink(missing_ok=True)
        _sync(path.parent)
    _write_plan(lock, None)


def _sync(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY | os.O_CLOEXEC)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _set_aside(path: Path, label_tr: str, note_tr: str, damage: Damage, lock: int) -> None:
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_nlink != 1:
        raise damage.cause
    base = f"{path.name}{BACKUP_MARK}{datetime.now():%Y%m%d-%H%M%S}"
    backup, n = path.with_name(base), 1
    while os.path.lexists(backup):
        n += 1
        backup = path.with_name(f"{base}-{n}")
    # Önce işaretli yeni dosya hazırlanır: disk doluysa burada durulur ve bozuk dosyaya hiç dokunulmamış olur.
    fresh = path.with_name(f".{path.name}.yeni")
    for suffix in ("", *_SIDECARS):
        Path(f"{fresh}{suffix}").unlink(missing_ok=True)
    try:
        _create_private(fresh)
        rebuilt = damage.only_indexes and _rebuild(path, fresh)
        if damage.only_indexes and not rebuilt:
            for suffix in ("", *_SIDECARS):
                Path(f"{fresh}{suffix}").unlink(missing_ok=True)
            _create_private(fresh)
        with closing(sqlite3.connect(str(fresh))) as conn:
            conn.execute(_MARKER_SQL)
            conn.execute("INSERT INTO yaver_recovery(recovered_at, backup_name, label_tr, note_tr, acknowledged) VALUES (?, ?, ?, ?, ?)",
                         (time.time(), backup.name, label_tr, _REBUILT_TR if rebuilt else note_tr, int(rebuilt)))
            conn.commit()
        _write_plan(lock, {"yedek": backup.name, "yeni": fresh.stat().st_ino})
        try:
            os.link(path, backup, follow_symlinks=False)
        except OSError:
            shutil.copy2(path, backup, follow_symlinks=False)  # sabit bağ desteklemeyen dosya sistemi
            _sync(backup)
        os.chmod(backup, 0o600)
        # Eski yan dosyalar yeni dosyaya uygulanmasın diye değişimden önce ayrılır.
        for suffix in _SIDECARS:
            side = Path(f"{path}{suffix}")
            if os.path.lexists(side):
                os.rename(side, f"{backup}{suffix}")
        _sync(path.parent)
        # Salt okuyan bir bağlantı taşımanın ortasında açıldıysa eski günlüğü anlatan bir dizin dosyası ve boş bir günlük
        # bırakmıştır; yeni kayda uygulanmasınlar. Dolu bir günlük, kilit almadan yazan biri var demektir: vazgeçilir.
        if any(_has_content(Path(f"{path}{s}")) for s in ("-wal", "-journal")):
            raise OSError(errno.EBUSY, "Kayıt, kurtarılırken kilit almayan bir süreç tarafından değiştirildi.", str(path))
        for suffix in _SIDECARS:
            Path(f"{path}{suffix}").unlink(missing_ok=True)
        os.replace(fresh, path)
        _sync(path.parent)
        _write_plan(lock, None)
    finally:
        for suffix in ("", *_SIDECARS):
            Path(f"{fresh}{suffix}").unlink(missing_ok=True)


def _create_private(path: Path) -> None:
    os.close(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600))


def recovered_at(path: Path | None) -> float:
    """Dosya bozulup yenilendiyse ve kullanıcı bunu onaylamadıysa zamanı, yoksa 0.0."""
    if path is None or not Path(path).is_file():
        return 0.0
    use = _Use(Path(path))
    try:
        use.acquire()
        with closing(sqlite3.connect(Path(path).absolute().as_uri() + "?mode=ro", uri=True, timeout=1.0)) as conn:
            row = conn.execute("SELECT MAX(recovered_at) FROM yaver_recovery WHERE acknowledged = 0").fetchone()
        return float(row[0] or 0.0)
    except sqlite3.OperationalError as exc:
        if "no such table" in str(exc):
            return 0.0
        raise
    finally:
        use.close()


def acknowledge(path: Path) -> None:
    with closing(connect(path)) as conn:
        conn.execute(_MARKER_SQL)
        conn.execute("UPDATE yaver_recovery SET acknowledged = 1")
        conn.commit()


def backups(path: Path) -> list[Path]:
    path = Path(path)
    return sorted(path.parent.glob(f"{path.name}{BACKUP_MARK}*"))


def delete_backups(path: Path) -> int:
    """Kullanıcı bu kaydı sildiğinde bozuk kopyası da geride kalmasın."""
    if not backups(path):
        return 0
    removed, use = 0, _Use(Path(path))
    try:
        use.acquire()  # yarım kalan kurtarma varsa önce geri alınır, taşınmış günlük yedekle birlikte silinmez
        for item in backups(path):
            if item.is_file() or item.is_symlink():
                item.unlink(missing_ok=True)
                removed += 1
    finally:
        use.close()
    return removed


def take_notices(directory: Path) -> list[str]:
    """Henüz bildirilmemiş kurtarmalar (arka planda yapılanlar dahil); her biri bir kez döner."""
    notices: list[str] = []
    names = {p.parent / p.name.split(BACKUP_MARK, 1)[0]
             for pattern in (f"*{BACKUP_MARK}*", f"*/*{BACKUP_MARK}*") for p in Path(directory).glob(pattern)}
    for path in sorted(names):
        if not path.is_file() or path.is_symlink():
            continue
        try:
            with closing(connect(path, timeout=2.0)) as conn:
                rows = conn.execute("SELECT rowid, label_tr, backup_name, note_tr FROM yaver_recovery WHERE announced = 0").fetchall()
                conn.executemany("UPDATE yaver_recovery SET announced = 1 WHERE rowid = ?", [(r[0],) for r in rows])
                conn.commit()
        except sqlite3.Error:
            continue
        notices.extend(" ".join(filter(None, (f"{label} bozulmuştu ve yenilendi.", note, f"Eski dosya silinmedi: {path.parent / name}")))
                       for _, label, name, note in rows)
    return notices
