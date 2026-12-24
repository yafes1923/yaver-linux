"""Narrow libalpm transaction adapter. Also installed, unchanged, in the root helper.

Preview uses NOLOCK and never calls refresh/commit. Execution holds libalpm's
transaction lock through prepare, comparison, snapshot and commit. No shell.
"""
import ctypes as C
import hashlib
import json
import os
import re
import subprocess
import platform
from pathlib import Path


class PackageError(ValueError):
    pass


def trusted_system_path(value):
    path=Path(value)
    if not path.is_absolute() or '..' in path.parts:raise PackageError('Sistem paket yolu doğrulanamadı.')
    for node in (path.resolve(),*path.resolve().parents):
        if not node.exists():continue
        info=node.stat()
        if info.st_uid!=0 or info.st_mode&0o022:raise PackageError('Paket yapılandırması veya yürütme yolu başka kullanıcılarca değiştirilebilir; işlem açılmadı.')


class List(C.Structure):
    pass


List._fields_ = [('data', C.c_void_p), ('prev', C.POINTER(List)), ('next', C.POINTER(List))]

class DownloadProgress(C.Structure):
    _fields_=[('downloaded',C.c_int64),('total',C.c_int64)]


def nodes(pointer):
    current = C.cast(pointer, C.POINTER(List))
    count = 0
    while current:
        count += 1
        if count > 100000: raise PackageError('Paket listesi sınırı aşıldı.')
        yield current.contents.data
        current = current.contents.next


def config(*args):
    try:
        result = subprocess.run(['/usr/bin/pacman-conf', *args], capture_output=True,
                                text=True, timeout=8, env={'PATH':'/usr/bin:/bin','LC_ALL':'C'})
    except FileNotFoundError:
        raise PackageError('Bu bilgisayarda pacman yok; bu bölüm yalnız Arch tabanlı dağıtımlarda çalışır.') from None
    if result.returncode: raise PackageError('Paket yöneticisi yapılandırması okunamadı.')
    return [line.strip() for line in result.stdout.splitlines() if line.strip()]


def signature_level(values):
    if 'PackageRequired' not in values or any(v in values for v in ('PackageNever','PackageOptional','PackageTrustAll')):
        raise PackageError('Paket imzası zorunlu ve güvenilir olmalı; işlem açılmadı.')
    level = 1
    if 'DatabaseRequired' in values: level |= 1 << 10
    elif 'DatabaseOptional' in values: level |= (1 << 10) | (1 << 11)
    if 'DatabaseTrustAll' in values: raise PackageError('Güvenilmeyen depo imzaları kabul edilmez.')
    return level


YAVER_HELPER_PACKAGE = "yaver-linux-helpers"
YAVER_HELPER_REPO = "yaver-local"
YAVER_HELPER_REPO_DIR = Path("/var/lib/yaver-repo")


def check_helper_repository() -> None:
    """Require the project repository and its signed local source for this package."""
    if YAVER_HELPER_REPO not in config("--repo-list"):
        raise PackageError(
            "Yaver yetkili yardımcıları için imzalı yaver-local deposu yapılandırılmamış. "
            "İmza doğrulaması kapatılmadan önce `tools/build_signed_helper_repo.py` ile imzalı yerel depo "
            "oluşturulup `/etc/pacman.conf` içinde `SigLevel = Required` ile tanımlanmalıdır "
            "(ön-denetim aşamasında durdurulduğu için sistem değişikliği ve snapshot yapılmadı)."
        )
    signature = config("-r", YAVER_HELPER_REPO, "SigLevel")
    if not signature_level(signature) & (1 << 10) or "DatabaseOptional" in signature:
        raise PackageError("Yaver yerel deposu hem paket hem depo veritabanı imzasını zorunlu kılmalı.")
    servers = config("-r", YAVER_HELPER_REPO, "Server")
    if not servers or any(server.rstrip("/") != YAVER_HELPER_REPO_DIR.as_uri() for server in servers):
        raise PackageError("Yaver yerel deposu için /var/lib/yaver-repo doğrulanamadı.")
    if not YAVER_HELPER_REPO_DIR.is_dir():
        raise PackageError("İmzalı Yaver depo dizini /var/lib/yaver-repo bulunamadı.")
    trusted_system_path(str(YAVER_HELPER_REPO_DIR))


def helper_repository_status() -> dict:
    """Read-only diagnostic of signed `yaver-local` repo, legacy Jarvis helpers, and Snapper readiness."""
    repo_configured = False
    repo_valid = False
    repo_error = ""
    try:
        repo_configured = YAVER_HELPER_REPO in config("--repo-list")
        check_helper_repository()
        repo_valid = True
    except PackageError as exc:
        repo_error = str(exc)

    pkg_installed = False
    pkg_version = ""
    import shutil as _shutil
    if _shutil.which("pacman"):
        r = subprocess.run(["pacman", "-Q", YAVER_HELPER_PACKAGE], capture_output=True, text=True, timeout=3, check=False)
        if r.returncode == 0 and r.stdout.strip():
            pkg_installed = True
            parts = r.stdout.strip().split()
            pkg_version = parts[1] if len(parts) > 1 else ""

    legacy_dir = Path("/usr/lib/jarvis-linux")
    legacy_helpers = sorted(
        name for name in ("management-helper", "admin-helper", "guardian-access-monitor")
        if (legacy_dir / name).is_file()
    )
    snapper_configs = sorted(
        p.name for p in Path("/etc/snapper/configs").iterdir() if p.is_file()
    ) if Path("/etc/snapper/configs").is_dir() else []

    remediation_tr = ""
    if not repo_valid:
        remediation_tr = (
            "İmzalı `yaver-local` deposu hazır değil; imza kontrolü zayıflatılmadı ve sistem değişikliği yapılmadı. "
            "Kurulum/güncelleme için `python tools/build_signed_helper_repo.py --print-bootstrap-steps` "
            "ve `docs/YETKILI_YARDIMCILAR.md` adımlarını izleyin."
        )
    return {
        "repo_name": YAVER_HELPER_REPO,
        "repo_dir": str(YAVER_HELPER_REPO_DIR),
        "repo_configured": repo_configured,
        "ready": repo_valid,
        "error_tr": repo_error,
        "package_name": YAVER_HELPER_PACKAGE,
        "package_installed": pkg_installed,
        "package_version": pkg_version,
        "legacy_jarvis_helpers": legacy_helpers,
        "snapper_configs": snapper_configs,
        "remediation_tr": remediation_tr,
    }


class Alpm:
    def __init__(self, progress=None, preview_database=None):
        if os.geteuid()==0:
            for path in ('/usr/bin/pacman-conf','/usr/lib/libalpm.so','/etc/pacman.conf'):trusted_system_path(path)
        distribution=platform.freedesktop_os_release()
        if not ({distribution.get('ID',''),*distribution.get('ID_LIKE','').split()} & {'arch','cachyos'}):
            raise PackageError('Bu dağıtım için doğrulanmış pacman yönetim yolu yok; sistem değişmedi.')
        self.lib = C.CDLL('/usr/lib/libalpm.so')
        self.lib.alpm_version.restype=C.c_char_p
        if C.sizeof(C.c_void_p)!=8 or self.lib.alpm_version().decode().split('.')[0]!='16':
            raise PackageError('Bu libalpm sürümü için işlem uyumluluğu doğrulanmadı; paket değişikliği kapalı.')
        self.handle = None
        self.transaction = False
        self.question = False
        self.progress = progress or (lambda *args: None)
        self.callbacks = []
        self._bind()
        root = config('RootDir')[0]
        database = config('DBPath')[0]
        if root != '/' or database != '/var/lib/pacman/':
            raise PackageError('Özel kök veya paket veritabanı bu yönetim akışında desteklenmiyor.')
        self.readonly=preview_database is not None
        if preview_database is not None:
            preview=Path(preview_database)
            if preview.is_symlink() or preview.stat().st_uid!=os.getuid() or preview.stat().st_mode&0o077 or (preview/'local').resolve()!=Path(database,'local').resolve():
                raise PackageError('Geçici salt okunur paket veritabanı doğrulanamadı.')
            database=str(preview.resolve())+'/'
        error = C.c_int()
        self.handle = self.lib.alpm_initialize(root.encode(), database.encode(), C.byref(error))
        if not self.handle: raise PackageError('Yerel paket veritabanı açılamadı.')
        try:
            for key, setter in [('CacheDir','cachedir'),('HookDir','hookdir'),('Architecture','architecture'),
                                ('IgnorePkg','ignorepkg'),('IgnoreGroup','ignoregroup'),('NoUpgrade','noupgrade'),('NoExtract','noextract')]:
                for value in config(key):
                    if os.geteuid()==0 and key in ('CacheDir','HookDir'):trusted_system_path(value)
                    self.check(getattr(self.lib,'alpm_option_add_'+setter)(self.handle,value.encode()))
            gpgdir=config('GPGDir')[0]
            if os.geteuid()==0:
                trusted_system_path(gpgdir)
                for name in ('pubring.gpg','pubring.kbx','trustdb.gpg','gpg.conf'):trusted_system_path(str(Path(gpgdir)/name))
            self.check(self.lib.alpm_option_set_gpgdir(self.handle,gpgdir.encode()))
            self.check(self.lib.alpm_option_set_checkspace(self.handle,1))
            self.check(self.lib.alpm_option_set_logfile(self.handle,b'/var/log/pacman.log'))
            sandbox = config('DownloadUser')
            if sandbox and hasattr(self.lib,'alpm_option_set_sandboxuser'):
                self.check(self.lib.alpm_option_set_sandboxuser(self.handle,sandbox[0].encode()))
            global_sig = config('SigLevel')
            self.check(self.lib.alpm_option_set_default_siglevel(self.handle,signature_level(global_sig)))
            self.databases = [];self.install_databases=[]
            for name in config('--repo-list'):
                if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,99}',name): raise PackageError('Depo kimliği doğrulanamadı.')
                values = config('-r',name,'SigLevel') or global_sig
                db = self.lib.alpm_register_syncdb(self.handle,name.encode(),signature_level(values))
                if not db: raise PackageError('Paket deposu açılamadı.')
                self.databases.append(db)
                usage_values=config('-r',name,'Usage') or ['All']
                usage=0
                for value in usage_values:
                    if value not in ('All','Sync','Search','Install','Upgrade'):raise PackageError('Depo kullanım kuralı desteklenmiyor.')
                    usage|={'All':15,'Sync':1,'Search':2,'Install':4,'Upgrade':8}[value]
                self.check(self.lib.alpm_db_set_usage(db,usage))
                if usage&4:self.install_databases.append(db)
                for server in config('-r',name,'Server'):
                    if not server.startswith(('https://','http://','file:///')): raise PackageError('Desteklenmeyen paket deposu adresi.')
                    self.check(self.lib.alpm_db_add_server(db,server.encode()))
            self.hold = config('HoldPkg')
            self._callbacks()
        except Exception:
            self.close()
            raise

    def _bind(self):
        p, s, i = C.c_void_p, C.c_char_p, C.c_int
        specs = {
            'alpm_initialize':(p,[s,s,C.POINTER(i)]),'alpm_release':(i,[p]),'alpm_errno':(i,[p]),'alpm_strerror':(s,[i]),
            'alpm_get_localdb':(p,[p]),'alpm_get_syncdbs':(p,[p]),'alpm_register_syncdb':(p,[p,s,i]),
            'alpm_db_add_server':(i,[p,s]),'alpm_db_get_name':(s,[p]),'alpm_db_get_pkg':(p,[p,s]),
            'alpm_db_set_usage':(i,[p,i]),'alpm_pkg_get_sha256sum':(s,[p]),'alpm_pkg_get_base64_sig':(s,[p]),
            'alpm_db_update':(i,[p,p,i]),'alpm_trans_init':(i,[p,i]),'alpm_sync_sysupgrade':(i,[p,i]),
            'alpm_add_pkg':(i,[p,p]),'alpm_remove_pkg':(i,[p,p]),'alpm_trans_prepare':(i,[p,C.POINTER(p)]),
            'alpm_trans_get_add':(p,[p]),'alpm_trans_get_remove':(p,[p]),'alpm_trans_commit':(i,[p,C.POINTER(p)]),
            'alpm_trans_release':(i,[p]),'alpm_pkg_get_name':(s,[p]),'alpm_pkg_get_version':(s,[p]),
            'alpm_pkg_get_db':(p,[p]),'alpm_pkg_get_size':(C.c_int64,[p]),'alpm_pkg_get_isize':(C.c_int64,[p]),
            'alpm_option_set_gpgdir':(i,[p,s]),'alpm_option_set_logfile':(i,[p,s]),
            'alpm_option_set_checkspace':(i,[p,i]),'alpm_option_set_default_siglevel':(i,[p,i]),
            'alpm_option_set_progresscb':(i,[p,p,p]),'alpm_option_set_questioncb':(i,[p,p,p]),
            'alpm_option_set_dlcb':(i,[p,p,p]),
        }
        for name in ('cachedir','hookdir','architecture','ignorepkg','ignoregroup','noupgrade','noextract'):
            specs['alpm_option_add_'+name]=(i,[p,s])
        if hasattr(self.lib,'alpm_option_set_sandboxuser'):specs['alpm_option_set_sandboxuser']=(i,[p,s])
        for name,(result,args) in specs.items():
            fn=getattr(self.lib,name);fn.restype=result;fn.argtypes=args

    def _callbacks(self):
        last_download={}
        progress_type=C.CFUNCTYPE(None,C.c_void_p,C.c_int,C.c_char_p,C.c_int,C.c_size_t,C.c_size_t)
        question_type=C.CFUNCTYPE(None,C.c_void_p,C.c_void_p)
        download_type=C.CFUNCTYPE(None,C.c_void_p,C.c_char_p,C.c_int,C.c_void_p)
        def progress(ctx,kind,name,percent,total,current):
            self.progress('progress',(name or b'').decode('utf-8','replace'),percent)
        def question(ctx,pointer):
            # The common union header is type, answer. Unknown questions abort.
            self.question=True
            C.cast(pointer,C.POINTER(C.c_int))[1]=0
        def download(ctx,name,kind,data):
            filename=(name or b'').decode('utf-8','replace')
            if kind==0:self.progress('download',filename,0)
            elif kind==1 and data:
                progress=C.cast(data,C.POINTER(DownloadProgress)).contents
                percent=max(0,min(100,int(progress.downloaded*100/progress.total))) if progress.total>0 else 0
                if last_download.get(filename)!=percent:
                    last_download[filename]=percent;self.progress('download',filename,percent)
        self.callbacks=[progress_type(progress),question_type(question),download_type(download)]
        for name,callback in zip(('progress','question','dl'),self.callbacks):
            self.check(getattr(self.lib,'alpm_option_set_'+name+'cb')(self.handle,C.cast(callback,C.c_void_p),None))

    def check(self,code):
        if code < 0:
            error=self.lib.alpm_errno(self.handle)
            detail=self.lib.alpm_strerror(error).decode('utf-8','replace')
            raise PackageError('Paket işlemi durdu: '+detail)

    def refresh(self):
        if self.readonly:raise PackageError('Salt okunur önizleme sistem deposunu yenileyemez.')
        if os.geteuid()!=0:raise PackageError('Depo yenilemesi güvenilir yetkili yardımcı gerektirir.')
        self.progress('refresh','Paket depoları denetleniyor',0)
        self.check(self.lib.alpm_db_update(self.handle,self.lib.alpm_get_syncdbs(self.handle),0))

    def prepare(self,operation,package='',locked=False,recursive_remove=False,extra_packages=None):
        if locked and getattr(self,'readonly',False):raise PackageError('Salt okunur önizleme işlem kilidi alamaz.')
        if operation not in ('update','install','remove'):raise PackageError('İşlem türü geçersiz.')
        if operation!='update' and not re.fullmatch(r'[a-z0-9][a-z0-9@._+\-]{0,79}',package):raise PackageError('Paket adı geçersiz.')
        remove_targets=[package] if operation=='remove' else []
        if operation=='remove' and extra_packages:
            for item in extra_packages:
                if not isinstance(item,str) or not re.fullmatch(r'[a-z0-9][a-z0-9@._+\-]{0,79}',item):
                    raise PackageError('Paket adı geçersiz.')
                if item not in remove_targets:
                    remove_targets.append(item)
            if len(remove_targets)>30:
                raise PackageError('Çoklu kaldırma paket sınırı (30) aşıldı.')
        if operation=='remove' and any(t in self.hold for t in remove_targets):
            raise PackageError('Korunan temel paket kaldırılamaz.')
        if operation == 'install' and package == YAVER_HELPER_PACKAGE:
            check_helper_repository()
        flags=(0 if locked else 1<<17) | (1<<13)
        if operation=='remove' and recursive_remove:
            # ALPM_TRANS_FLAG_RECURSE (1 << 5): remove target's unused dependency-only packages, preserving shared & explicit packages.
            flags |= (1<<5)
        self.check(self.lib.alpm_trans_init(self.handle,flags))
        self.transaction=True
        local=self.lib.alpm_get_localdb(self.handle)
        if operation in ('update','install'):
            # Installing a single package always includes the full system upgrade.
            self.check(self.lib.alpm_sync_sysupgrade(self.handle,0))
        if operation=='install':
            candidates = getattr(self, 'install_databases', self.databases)
            if package == YAVER_HELPER_PACKAGE:
                candidates = [db for db in candidates if self.lib.alpm_db_get_name(db).decode() == YAVER_HELPER_REPO]
            selected=next((ptr for db in candidates if (ptr:=self.lib.alpm_db_get_pkg(db,package.encode()))),None)
            if not selected:
                if package == YAVER_HELPER_PACKAGE:
                    raise PackageError("Yaver yardımcı paketi imzalı yaver-local depo veritabanında bulunamadı.")
                raise PackageError('Paket güvenilir sistem depolarında bulunamadı. AUR veya yeni kaynak otomatik eklenmez.')
            queued={self.lib.alpm_pkg_get_name(pkg).decode(): pkg for pkg in nodes(self.lib.alpm_trans_get_add(self.handle))}
            if package not in queued:
                self.check(self.lib.alpm_add_pkg(self.handle,selected))
            elif package == YAVER_HELPER_PACKAGE:
                source = self.lib.alpm_pkg_get_db(queued[package])
                if not source or self.lib.alpm_db_get_name(source).decode() != YAVER_HELPER_REPO:
                    raise PackageError("Yaver yardımcı paketi için imzalı yerel depo önceliği doğrulanamadı.")
        if operation=='remove':
            for target_pkg in remove_targets:
                selected=self.lib.alpm_db_get_pkg(local,target_pkg.encode())
                if not selected:raise PackageError(f'Bu paket kurulu değil: {target_pkg}')
                self.check(self.lib.alpm_remove_pkg(self.handle,selected))
        data=C.c_void_p()
        self.check(self.lib.alpm_trans_prepare(self.handle,C.byref(data)))
        if self.question:raise PackageError('İşlem ek paket/provider seçimi gerektiriyor; otomatik yanıt verilmedi.')
        changes=[]
        for direction, getter in (('install',self.lib.alpm_trans_get_add),('remove',self.lib.alpm_trans_get_remove)):
            for pkg in nodes(getter(self.handle)):
                name=self.lib.alpm_pkg_get_name(pkg).decode()
                previous=self.lib.alpm_db_get_pkg(local,name.encode())
                db=self.lib.alpm_pkg_get_db(pkg)
                changes.append({'name':name,'old':self.lib.alpm_pkg_get_version(previous).decode() if previous else '',
                    'new':self.lib.alpm_pkg_get_version(pkg).decode() if direction=='install' else '',
                    'source':self.lib.alpm_db_get_name(db).decode() if db else 'local','operation':direction,
                    'download':int(self.lib.alpm_pkg_get_size(pkg)) if direction=='install' else 0,
                    'installed_size':int(self.lib.alpm_pkg_get_isize(pkg)),
                    'identity':hashlib.sha256((self.lib.alpm_pkg_get_sha256sum(pkg) or b'')+(self.lib.alpm_pkg_get_base64_sig(pkg) or b'')).hexdigest() if direction=='install' else ''})
        return sorted(changes,key=lambda row:(row['operation'],row['name']))

    def commit(self):
        if getattr(self,'readonly',False) or os.geteuid()!=0 or not self.transaction:raise PackageError('Yetkili ve hazırlanmış işlem gerekli.')
        data=C.c_void_p()
        self.check(self.lib.alpm_trans_commit(self.handle,C.byref(data)))
        if self.question:raise PackageError('İşlem ek karar istedi; sonuç yeniden kontrol edilmeli.')

    def add_hook_dir(self,path):
        trusted_system_path(str(path))
        self.check(self.lib.alpm_option_add_hookdir(self.handle,str(path).encode()+b'/'))

    def observed_versions(self,changes):
        local=self.lib.alpm_get_localdb(self.handle)
        observed={}
        for row in changes:
            pkg=self.lib.alpm_db_get_pkg(local,row['name'].encode())
            observed[row['name']]=self.lib.alpm_pkg_get_version(pkg).decode() if pkg else ''
        return observed

    def verify(self,changes):
        versions=self.observed_versions(changes)
        return all(versions[row['name']]==row['new'] for row in changes)

    def close(self):
        if not self.handle:
            return
        handle=self.handle
        transaction_ok=not self.transaction or self.lib.alpm_trans_release(handle)==0
        release_ok=self.lib.alpm_release(handle)==0
        self.handle=None
        self.transaction=False
        if not transaction_ok or not release_ok:
            raise PackageError('Paket işlem kilidinin güvenli biçimde bırakıldığı doğrulanamadı.')


def digest(plan):
    return hashlib.sha256(json.dumps(plan,sort_keys=True,separators=(',',':')).encode()).hexdigest()
