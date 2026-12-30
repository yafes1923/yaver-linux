"""Qt frontend for reviewed, asynchronous package transactions."""
import json
import os
import re
import stat
import time
import uuid
import sys
from zipfile import BadZipFile, ZipFile
from pathlib import Path
from PySide6.QtCore import QObject, Property, Signal, Slot, QProcess, QProcessEnvironment, QTimer
from ..jobs import JsonWorker
from ..security import Mode, PolicyError
from ..diagnostics import sanitize
from .desktop import foreground_session
from .native_alpm import digest
from .package_policy import is_routine_polkit_package_review, request_valid, requires_snapshot


class PackageService(QObject):
    REVIEW_TTL_MS = 120_000
    changed=Signal()
    progressChanged=Signal()
    finished=Signal(str)
    operationChanged=Signal(str,str,str,str)

    def __init__(self,parent=None,worker=None,presence=None):
        super().__init__(parent)
        self.worker=worker or JsonWorker('yaver_linux.actions.package_worker',self,limit=1_000_000,idle_ms=60_000)
        self.worker.result.connect(self._preview)
        self.worker.failed.connect(self._error)
        self.presence=presence or foreground_session
        self.ban_check=None
        self._mode=Mode.ADVICE
        self._review={};self._meta={};self._digest='';self._issued=0;self._state='';self._output='';self._busy=False;self._percent=0
        self._backup_failed=False;self._committing=False;self._final=False;self._generation=0
        self._backup_status=''
        self._fresh=False
        self._direct_polkit=False
        self._dispatching_direct_polkit=False
        self._request_source=''
        self._user_initiated=False
        self._exact_match=False
        self._tainted=False
        self._dispatching_user_initiated=False
        self._dispatching_exact_match=False
        self._operation_id="";self._operation_name="";self.details={};self._staged=None;self._waiting_detached=False
        self._operation_started=0.0;self._last_duration_ms=None;self._last_error='';self._last_review={}
        self._receipt_timer=QTimer(self);self._receipt_timer.setInterval(750)
        self._receipt_timer.timeout.connect(self._poll_receipt)
        self._review_ttl_ms = self.REVIEW_TTL_MS
        self._ttl_timer = QTimer(self)
        self._ttl_timer.setSingleShot(True)
        self._ttl_timer.setInterval(self._review_ttl_ms)
        self._ttl_timer.timeout.connect(self._expire_review)
        self._progress_timer = QTimer(self)
        self._progress_timer.setSingleShot(True)
        self._progress_timer.setInterval(125)
        self._progress_timer.timeout.connect(self._publish_progress)
        self._pending_progress = None
        self.changed.connect(self.progressChanged)
        self.helper=Path('/usr/lib/yaver-linux/management-helper')
        self.process=QProcess(self)
        self._request=None
        self._nonce=''
        self.process.started.connect(self._write_request)
        self.process.readyReadStandardOutput.connect(self._read)
        self.process.readyReadStandardError.connect(self.process.readAllStandardError)
        self.process.finished.connect(self._ended)
        self.process.errorOccurred.connect(self._process_error)
        self._buffer=b''

    @Property('QVariantMap',notify=changed)
    def review(self):return self._review
    @Property(bool,notify=changed)
    def hasReview(self):return bool(self._review)
    @Property('QVariantMap',notify=changed)
    def meta(self):return self._meta
    @Property(str,notify=changed)
    def reviewDigest(self):return self._digest
    @Property(bool,notify=changed)
    def busy(self):return self._busy
    @Property(bool,notify=changed)
    def active(self):
        return self._busy or self._state in ('Onay bekliyor','Yedek onayı bekliyor')

    @Property(str,notify=progressChanged)
    def state(self):return self._state
    @Property(str,notify=progressChanged)
    def output(self):return self._output
    @Property(int,notify=progressChanged)
    def percent(self):return self._percent
    @Property(bool,notify=changed)
    def backupFailed(self):return self._backup_failed
    @Property(str,notify=changed)
    def backupStatus(self):return self._backup_status
    @Property(bool,notify=changed)
    def canApprove(self):
        return bool(self._review and self._state in ('Onay bekliyor','Yedek onayı bekliyor') and not self._busy and self._mode!=Mode.ADVICE and
                    self._review['mode']==self._mode.value and (self._review['risk']<3 or self._mode==Mode.ROOT))
    @Property(str,notify=changed)
    def confirmationTarget(self):return self._review.get('package') or 'sistem güncellemesi'
    @Property(bool,notify=changed)
    def requiresTypedConfirmation(self):
        return False
    @Property(bool,notify=changed)
    def requiresSecondDialog(self):
        from .catalog import requires_second_dialog_review
        return requires_second_dialog_review(self._review, self._mode.value, backup_failed=self._backup_failed)

    def set_mode(self,mode,preserve_pending=False):
        self._mode=mode
        if not preserve_pending and self.active:self.cancel()
        self.changed.emit()

    def set_next_direct_polkit(self, enabled=True):
        self._next_direct_polkit = bool(enabled)

    def set_next_request_context(self, *, user_initiated=None, exact_match=None, source=None, tainted=False):
        self._next_request_context = {
            'user_initiated': user_initiated,
            'exact_match': exact_match,
            'source': source,
            'tainted': bool(tainted),
        }

    def prepare(self,operation,package='',provider='pacman',scope='system',packages=None,direct_polkit=None,*,user_initiated=None,exact_match=None,source=None,tainted=False):
        if self._busy or self.process.state()!=QProcess.ProcessState.NotRunning:return False
        extra_pkgs = list(packages) if (packages and len(packages) > 1 and operation == 'remove' and provider == 'pacman') else None
        if provider=='flatpak':
            from .flatpak_worker import validate
            validate(operation,package,self._mode.value,scope)
        elif provider=='apt':
            from .apt_worker import validate
            validate(operation,package,self._mode.value,scope)
        elif provider=='pacman':request_valid(operation,package,self._mode.value,packages=extra_pkgs)
        elif provider=='aur':raise PolicyError('AUR kurulumu bu sürümde kapalı. PKGBUILD ve kaynak incelemesi ile izole derleme gerekir; AUR yardımcısına genel root izni verilmez.')
        else:raise PolicyError('Paket kaynağı desteklenmiyor.')
        if self.active:self.reject()
        use_direct = getattr(self, '_next_direct_polkit', False) if direct_polkit is None else bool(direct_polkit)
        self._next_direct_polkit = False
        pending_ctx = getattr(self, '_next_request_context', None)
        self._next_request_context = None
        if pending_ctx:
            if user_initiated is None:
                user_initiated = pending_ctx.get('user_initiated')
            if exact_match is None:
                exact_match = pending_ctx.get('exact_match')
            if source is None:
                source = pending_ctx.get('source')
            if not tainted:
                tainted = bool(pending_ctx.get('tainted'))
        self._tainted = bool(tainted)
        if self._tainted:
            self._request_source = 'tainted'
        elif source is not None:
            self._request_source = str(source).strip().lower()
        elif user_initiated is True:
            self._request_source = 'user'
        elif user_initiated is False:
            self._request_source = 'model'
        else:
            self._request_source = ''
        self._user_initiated = (
            bool(user_initiated) if user_initiated is not None else (self._request_source == 'user')
        ) and not self._tainted
        self._exact_match = False if exact_match is None else bool(exact_match)
        self._direct_polkit = bool(use_direct and provider in ('pacman', 'apt') and self._mode == Mode.ROOT)
        self._operation_id=uuid.uuid4().hex
        self._operation_started=time.monotonic();self._last_duration_ms=None;self._last_error='';self._last_review={}
        self._operation_name={'install':'Paket kurulumu','remove':'Paket kaldırma','update':'Sistem güncellemesi'}[operation]
        if provider=='flatpak':self._operation_name='Flatpak · '+self._operation_name
        elif provider=='apt':self._operation_name='APT · '+self._operation_name
        if extra_pkgs:
            self._operation_name += f" · {package} (+{len(extra_pkgs)-1})"
        elif package:
            self._operation_name+=' · '+package
        self._ttl_timer.stop()
        self.details={};self._staged=None;self._nonce='';self._waiting_detached=False
        self._review={};self._meta={};self._backup_failed=False;self._busy=True;self._final=False
        self._backup_status='';self._fresh=False
        self._state='Paket kaynağı ve bağımlılıklar denetleniyor';self._output='';self.changed.emit()
        self._record('Hazırlanıyor',self._state)
        data={'operation':operation,'package':package,'mode':self._mode.value}
        if extra_pkgs:
            data['packages']=extra_pkgs
        if provider in ('flatpak','apt'):data.update(provider=provider,scope=scope)
        if self.worker.submit(data,timeout=30000) is False:
            self._error('Paket işçisi meşgul; işlem başlatılmadı.')
        return True

    def _preview(self,data):
        if not self._busy:return
        self._busy=False
        review=data.get('review',{})
        if review.get('mode')!=self._mode.value:
            self._error('Mod değişti; eski paket planı iptal edildi.');return
        if data.get('digest')!=digest(review):self._error('Paket planı doğrulanamadı.');return
        self._review=review;self._last_review=dict(review);self._meta=dict(data.get('meta') or {});self._digest=data['digest'];self._issued=time.time()
        self._backup_status=str(data.get('backup',''))
        self._fresh=data.get('fresh') is True
        if review.get('operation')=='install' and not review.get('changes') and self._meta.get('alreadyInstalledShortCircuit'):
            summary = self.describe(compact=True)
            self._finish('Tamamlandı', summary)
            return
        direct = bool(
            self._direct_polkit
            and is_routine_polkit_package_review(
                review,
                self._meta,
                mode_value=self._mode.value,
                backup_failed=self._backup_failed,
                source=self._request_source,
                exact_match=self._exact_match,
                tainted=self._tainted,
            )
            and self.presence()
        )
        self._direct_polkit = False
        self._state='Onay bekliyor'
        if not direct:
            self._ttl_timer.start(self._review_ttl_ms)
        else:
            self._ttl_timer.stop()
        preview_full = self.describe(direct_polkit=direct)
        preview_compact = self.describe(compact=True, direct_polkit=direct)
        self._record('Çalışıyor' if direct else self._state, preview_full)
        self.changed.emit()
        self.finished.emit(preview_compact)
        if direct:
            # Routine scoped Root pacman/apt operation: informative preview already surfaced;
            # proceed directly to mandatory OS Polkit authorization without a redundant Yaver confirmation.
            self._dispatching_direct_polkit = True
            self._dispatching_user_initiated = bool(self._user_initiated)
            self._dispatching_exact_match = bool(self._exact_match)
            try:
                self.approve(False, '', self._digest)
            finally:
                self._dispatching_direct_polkit = False
                self._dispatching_user_initiated = False
                self._dispatching_exact_match = False

    @staticmethod
    def _format_size(num_bytes):
        if not isinstance(num_bytes, (int, float)) or num_bytes <= 0:
            return ''
        if num_bytes >= 1024 * 1024 * 1024:
            return f"{num_bytes / (1024 ** 3):.2f} GiB".replace('.', ',')
        if num_bytes >= 1024 * 1024:
            return f"{num_bytes / (1024 ** 2):.1f} MiB".replace('.', ',')
        return f"{max(1, round(num_bytes / 1024))} KiB"

    def describe(self, *, compact=False, direct_polkit=False):
        if not self._review:return self._state
        op = self._review['operation']
        pkg = self._review.get('package', '')
        provider = self._review.get('provider') or 'pacman'
        changes = self._review['changes']
        meta = self._meta or {}

        if not changes:
            if op == 'update' and not self._fresh:
                return 'Yerel depo veritabanında bekleyen paket görünmüyor; güncel depo durumu henüz doğrulanmadı. Onayla güncel depolar denetlenir; paket listesi oluşursa uygulanmadan önce yeniden onay istenir.'
            if op == 'install' and pkg and meta.get('installed'):
                ver = meta.get('installedVersion') or ''
                repo = meta.get('repo') or ''
                distro = meta.get('distro') or ''
                src_parts = [p for p in (distro, meta.get('manager') or ('apt (PackageKit)' if provider == 'apt' else 'pacman'), f"{repo} deposu" if repo and repo != 'local' else '') if p]
                src_txt = f" ({' · '.join(src_parts)})" if src_parts else ''
                if meta.get('updateAvailable') and meta.get('targetVersion'):
                    return (
                        f"{pkg} zaten kurulu (kurulu sürüm: {ver}; depoda güncel sürüm: {meta['targetVersion']}){src_txt}. "
                        "Yeniden kurulum gerekmiyor ve ilgisiz sistem güncellemesi otomatik başlatılmadı. "
                        "Güncellemek istersen ayrıca “sistemi güncelle” diyebilirsin."
                    )
                return (
                    f"{pkg} zaten kurulu{f' (sürüm: {ver})' if ver else ''}{src_txt}. "
                    "Yeniden kurulum gerekmiyor ve sistem güncellemesi başlatılmadı. "
                    "İstersen ayrıca “sistemi güncelle” diyerek sistem güncellemelerini kontrol edebilirsin."
                )
            return 'Güncel depo bilgilerine göre değişiklik gerekmiyor.' if self._fresh else 'İstenen paket zaten kurulu. Güncel depo sürümü henüz doğrulanmadı.'

        total_dl = sum(max(0, int(r.get('download', 0) or 0)) for r in changes)
        total_dl_txt = self._format_size(total_dl)
        target_row = next((r for r in changes if pkg and r.get('name') == pkg), None)
        distro = meta.get('distro') or ''
        manager = 'Flatpak' if provider == 'flatpak' else ('apt (PackageKit)' if provider == 'apt' else (meta.get('manager') or 'pacman'))
        repo = (target_row.get('source') if target_row else meta.get('repo')) or ''
        src_parts = [p for p in (distro if provider != 'flatpak' else '', manager, f"{repo} deposu" if repo and repo != 'local' else '') if p]
        source_line = ' · '.join(src_parts) if src_parts else manager

        lines = []
        if op == 'install' and pkg:
            if meta.get('installed') and not target_row:
                ver = meta.get('installedVersion') or meta.get('targetVersion') or ''
                lines.append(f"{pkg} zaten kurulu{f' ({ver})' if ver else ''}.")
            elif target_row:
                status_txt = f"Güncellenecek ({target_row['old']} → {target_row['new']})" if target_row.get('old') else f"Kurulu değil → {target_row.get('new', '')}"
                lines.append(f"Kurulum planı hazır: {pkg} ({status_txt})")
            else:
                lines.append(f"Kurulum planı hazır: {pkg}")
            lines.append(f"Kaynak: {source_line}")
            dep_count = int(meta.get('dependencyCount', 0) or 0)
            upg_count = int(meta.get('upgradeCount', 0) or 0)
            if not meta:
                dep_count = sum(1 for r in changes if r.get('name') != pkg and not r.get('old'))
                upg_count = sum(1 for r in changes if r.get('name') != pkg and r.get('old') and r.get('old') != r.get('new'))
            target_dl_txt = self._format_size(meta.get('targetDownload') or (target_row.get('download', 0) if target_row else 0))
            dep_dl_txt = self._format_size(meta.get('dependencyDownload', 0))
            upg_dl_txt = self._format_size(meta.get('upgradeDownload', 0))
            detail_bits = []
            if target_dl_txt:
                detail_bits.append(f"Hedef paket: {target_dl_txt}")
            if dep_count:
                detail_bits.append(f"{dep_count} ek bağımlılık" + (f" ({dep_dl_txt})" if dep_dl_txt else ''))
            if upg_count:
                detail_bits.append(f"{upg_count} sistem güncellemesi" + (f" ({upg_dl_txt})" if upg_dl_txt else ''))
            elif len(changes) > 1 and not dep_count:
                detail_bits.append(f"toplam {len(changes)} paket")
            if total_dl_txt and (dep_count or upg_count):
                detail_bits.append(f"Toplam indirme: {total_dl_txt}")
            elif total_dl_txt and not target_dl_txt:
                detail_bits.append(f"İndirme: {total_dl_txt}")
            if detail_bits:
                lines.append(' · '.join(detail_bits) + '.')
        elif op == 'remove' and pkg:
            ver = (target_row.get('old') if target_row else meta.get('installedVersion')) or ''
            lines.append(f"Kaldırma planı hazır: {pkg}{f' ({ver})' if ver else ''} · Kurulu (kaldırılacak)")
            lines.append(f"Kaynak: {source_line}")
            unused_deps = list(meta.get('unusedDependencies') or ())
            other_rem = sum(1 for r in changes if r.get('name') != pkg)
            if other_rem:
                dep_names = [r['name'] for r in changes if r.get('name') != pkg][:6]
                lines.append(f"Artık kullanılmayacak {other_rem} bağımlılık birlikte kaldırılacak: {', '.join(dep_names)}{'…' if other_rem > 6 else ''}.")
            elif unused_deps:
                dep_names = [d['name'] for d in unused_deps if isinstance(d, dict) and d.get('name')][:6]
                lines.append(f"Yalnızca bu uygulamaya bağlı {len(unused_deps)} artık bağımlılık tespit edildi: {', '.join(dep_names)}{'…' if len(unused_deps) > 6 else ''}.")
            res = meta.get('residuals') if isinstance(meta.get('residuals'), dict) else {}
            if res.get('total_items'):
                res_sz = self._format_size(res.get('total_bytes', 0))
                parts_r = []
                if res.get('config_paths'):
                    parts_r.append(f"{len(res['config_paths'])} yapılandırma")
                if res.get('cache_paths'):
                    parts_r.append(f"{len(res['cache_paths'])} önbellek")
                if res.get('data_paths'):
                    parts_r.append(f"{len(res['data_paths'])} uygulama verisi")
                if res.get('desktop_entries'):
                    parts_r.append(f"{len(res['desktop_entries'])} masaüstü girdisi")
                if res.get('user_services'):
                    parts_r.append(f"{len(res['user_services'])} kullanıcı servisi")
                lines.append(
                    f"Kaldırma sonrası temizlenecek uygulama kalıntıları ({res['total_items']} öğe"
                    + (f" · {res_sz}" if res_sz else '')
                    + "): " + ', '.join(parts_r) + " (tek onayla temizlenir; paylaşılan bağımlılıklar ve kişisel veriler korunur)."
                )
            else:
                lines.append("Paylaşılan bağımlılıklar, ilgisiz yetim paketler ve kişisel veriler korunur.")
        else:
            lines.append(f"Sistem güncellemesi planı hazır: {len(changes)} paket{f' · İndirme: {total_dl_txt}' if total_dl_txt else ''} ({source_line}).")
            if self._backup_status:
                lines.append(f"Yedek / Kurtarma: {self._backup_status}")
            if not compact:
                for row in changes[:10]:
                    lines.append(f"• {row['name']}: {row['old'] or 'kurulu değil'} → {row['new'] or 'kaldırılacak'} ({row['source']})")

        if not compact and op != 'update' and len(changes) > 1:
            for row in changes[:10]:
                if row.get('name') != pkg:
                    lines.append(f"• {row['name']}: {row['old'] or 'kurulu değil'} → {row['new'] or 'kaldırılacak'} ({row['source']})")

        single_apt_remove = (
            provider == 'apt'
            and op == 'remove'
            and bool(pkg)
            and len(changes) == 1
            and isinstance(changes[0], dict)
            and str(changes[0].get('name') or '') == pkg
            and len(self._review.get('packages') or ()) <= 1
        )
        if self._review['risk'] == 3 and not single_apt_remove:
            if op == 'update':
                lines.append('Temel sistem, çekirdek veya sürücü paketleri içeriyor.')
            elif op == 'remove':
                lines.append('Kritik sistem paketi etkileniyor: Root modu, açık onay ve yönetici yetkilendirmesi (Polkit) gerekir.')
            else:
                lines.append('Kritik sistem, çekirdek veya sürücü paketleri etkileniyor: Root modu ve yönetici yetkilendirmesi (Polkit) gerekir.')

        if self._mode == Mode.ADVICE:
            lines.append('Sadece Öneri modunda çalıştırılmaz.')
        elif provider == 'flatpak' and self._review.get('scope') == 'user':
            lines.append('Onayladığında kullanıcı alanında uygulanır; yönetici şifresi gerekmez.')
        elif direct_polkit:
            lines.append('İşlem önizlemesi hazırlandı; ek Yaver onayı olmadan doğrudan yönetici yetkilendirmesi (Polkit) açılıyor. Şifren Yaver’e girmez.')
        else:
            lines.append('İnceleyip onay verebilir veya iptal edebilirsin; onayladığında yönetici yetkilendirmesi (Polkit) açılır, şifren Yaver’e girmez.')

        if compact and len(changes) > 1:
            lines.append('Tam paket listesi işlem kartındaki Teknik ayrıntılar bölümünde.')
        return '\n'.join(lines)

    @staticmethod
    def _trusted(path):
        for item in (path,*path.resolve().parents):
            info=item.stat()
            if info.st_uid!=0 or info.st_mode&0o022:raise PolicyError('Yetkili yardımcı güvenilir sistem konumunda kurulu değil.')
        if not path.is_file() or not os.access(path,os.X_OK):raise PolicyError('Yetkili yardımcı kurulu değil; paket işlemi başlatılmadı.')

    def _check_helper_protocol(self):
        try:
            with ZipFile(self.helper) as archive:
                if (archive.getinfo('protocol-version').file_size==1 and archive.read('protocol-version')==b'2'
                        and archive.getinfo('exit-status').file_size==1 and archive.read('exit-status')==b'1'):
                    return
        except (OSError,BadZipFile,KeyError):
            pass
        raise PolicyError('Kurulu paket yardımcısı eski. Doğrulanmış paket sonucu ve snapshot koruması için yardımcı güncellenmeli; işlem başlatılmadı.')

    @Slot(bool,str,str)
    def approve(self,backup_override=False,confirmation='',approval_digest=''):
        if not self.canApprove:return
        try:
            if not self.presence():raise PolicyError('İşlem onayı etkin yerel Yaver penceresinde verilmeli.')
            if approval_digest!=self._digest:raise PolicyError('İşlem planı değişti. Devam etmek için yeni listeyi inceleyip yeniden onaylayın.')
            if time.time()-self._issued>120:raise PolicyError('Paket planının süresi doldu. Devam etmek için yeniden kontrol edin.')
            if callable(self.ban_check):
                ban_kind,ban_why=self.ban_check(self._review)
                if ban_kind=='hard':raise PolicyError(ban_why)
            if backup_override and requires_snapshot(self._review):
                raise PolicyError('Sistem güncellemesinde doğrulanmış snapshot zorunludur.')
            if backup_override and not self._backup_failed:raise PolicyError('Yedek istisnası için önce başarısız yedek sonucunu incele.')
            if self._backup_failed and not backup_override:raise PolicyError('Yedek başarısız; devam için ayrı onay gerekli.')
            provider=self._review.get('provider')
            self_worker=provider in ('flatpak','apt')
            if not self_worker:
                self._trusted(self.helper);self._trusted(Path('/usr/bin/pkexec'))
                self._check_helper_protocol()
            request={'review':self._review,'digest':self._digest,'issued':time.time(),'nonce':uuid.uuid4().hex,'backup_override':bool(backup_override)}
            if provider == 'apt' and self._dispatching_direct_polkit:
                request['direct_polkit'] = True
                request['user_initiated'] = bool(self._dispatching_user_initiated)
                request['exact_match'] = bool(self._dispatching_exact_match)
            self._ttl_timer.stop()
            self._nonce=request['nonce']
            self._busy=True;self._committing=False;self._final=False;self._staged=None;self._buffer=b'';self._percent=0
            self._operation_started=time.monotonic();self._last_duration_ms=None;self._last_error=''
            self._state='Sistem yetkilendirmesi bekleniyor';self._output=''
            environment=QProcessEnvironment()
            for key in ('HOME','LANG','DISPLAY','WAYLAND_DISPLAY','XDG_RUNTIME_DIR','DBUS_SESSION_BUS_ADDRESS','XAUTHORITY'):
                if key in os.environ:environment.insert(key,os.environ[key])
            environment.insert('PATH','/usr/bin:/bin')
            if self_worker:environment.insert('PYTHONPATH',str(Path(__file__).resolve().parents[2]))
            self.process.setProcessEnvironment(environment)
            self._request=request
            if provider=='flatpak':
                self.process.start(sys.executable,['-m','yaver_linux.actions.flatpak_worker'])
            elif provider=='apt':
                self.process.start(sys.executable,['-m','yaver_linux.actions.apt_worker'])
            else:
                self.process.start('/usr/bin/pkexec',[str(self.helper)])
            self._record('Hazırlanıyor',self._state)
            self._receipt_timer.start()
            self.changed.emit()
        except (ValueError,OSError) as exc:self._error(str(exc) if isinstance(exc,PolicyError) else 'Yetkili yardımcı kurulu değil; sistem değişmedi.')

    def _write_request(self):
        if self._request is None:return
        request,self._request=self._request,None
        self.process.write((json.dumps(request)+'\n').encode());self.process.closeWriteChannel()

    def _read(self):
        if not self.process.bytesAvailable():return
        lines = (self._buffer + bytes(self.process.readAllStandardOutput())).split(b'\n')
        self._buffer = lines.pop()
        if len(self._buffer) > 1_000_000:
            self._buffer = b''
        for raw in lines:
            if len(raw) > 1_000_000:
                continue
            try:event=json.loads(raw)
            except ValueError:continue
            if isinstance(event,dict):self._event(event)

    def _publish_progress(self):
        event, self._pending_progress = self._pending_progress, None
        if event is None or not self._busy or self._final or self._staged is not None:
            return
        percent, package, stage = event
        state = ('Paketler indiriliyor' if stage == 'download' else
                 'Paket kancaları ve süreç çıkışı bekleniyor' if percent == 100 else
                 'Paket işlemi sürüyor')
        output = sanitize(package)[:200] + ' · %' + str(percent)
        if (self._percent, self._state, self._output) != (percent, state, output):
            self._percent, self._state, self._output = percent, state, output
            self.progressChanged.emit()

    def _clear_pending_progress(self):
        self._progress_timer.stop()
        self._pending_progress = None

    def _event(self,event):
        if not self._busy or self._final:
            return
        kind=event.get('event')
        if kind in ('result','review_changed','backup_failed','auth_required'):
            if self._staged is None:
                self._staged=event
            self._state='Süreç kapanışı ve paket sonucu doğrulanıyor'
        elif self._staged is not None:
            return
        elif kind=='progress':
            try: percent=max(0,min(100,int(event.get('percent',0))))
            except (ValueError,TypeError,OverflowError): return
            self._pending_progress = (percent, str(event.get('package', ''))[:2000], event.get('stage'))
            if not self._progress_timer.isActive():
                self._progress_timer.start()
            return
        elif kind in ('snapshot_verified','committing','verifying'):
            if kind=='committing':
                self._committing=True
            self._state={'snapshot_verified':'Güncelleme öncesi snapshot doğrulandı',
                         'committing':'Onaylanan paketler uygulanıyor',
                         'verifying':'Kurulu sürümler ve işlem kancaları doğrulanıyor'}[kind]
            self._output=sanitize(str(event.get('text','')))
            self._record('Doğrulanıyor' if kind=='verifying' else 'Çalışıyor',self._state)
        self._clear_pending_progress()
        self.changed.emit()

    def _process_error(self,error):
        if self._busy and error==QProcess.ProcessError.FailedToStart:
            self._error('Sistem yetkilendirmesi başlatılamadı; paket değişikliği doğrulanmadı.')

    def _poll_receipt(self):
        if not self._busy or self._final:
            self._receipt_timer.stop()
            return
        # A sealed receipt is published after release of the package lock,
        # even if the waiting polkit process has yet to deliver its exit signal.
        outcome=self._read_outcome()
        if outcome and type(outcome.get('exit_code')) is int and outcome.get('protocol')==2:
            pid=outcome.get('worker_pid')
            if type(pid) is int and pid>1 and self._worker_exited(pid):
                self._settle(outcome,outcome['exit_code'])
                return
        if self._waiting_detached and not self._detached_running() and not outcome:
            # Check again after the active marker disappears (receipt publication
            # and marker removal are separate filesystem operations).
            if not self._read_outcome():
                self._error('Yetkili paket süreci kapandı ancak sonucu doğrulanamadı. Paket geçmişini denetle.')

    def _detached_running(self):
        marker=self._read_ledger('active',32)
        if not marker or not marker.isdigit():
            return False
        return int(marker)>1 and not self._worker_exited(int(marker))

    @staticmethod
    def _worker_exited(pid):
        try:
            data=Path('/proc',str(pid),'stat').read_text().rsplit(')',1)[-1].split()
        except FileNotFoundError:
            return True
        except OSError:
            return False
        return bool(data and data[0] in ('Z','X'))

    def _ended(self,code,*args):
        if not self._busy or self._final:
            return
        self._read()
        outcome=self._read_outcome() or self._staged
        if (outcome and outcome.get('protocol')==2 and type(outcome.get('exit_code')) is int
                and outcome['exit_code']==code
                and (not args or args[0]==QProcess.ExitStatus.NormalExit)):
            self._settle(outcome,code)
        elif self._detached_running():
            self._waiting_detached=True
            self._state='Yetkili paket süreci ve sonuç doğrulaması bekleniyor'
            self.changed.emit()
        elif outcome and self._review.get('provider') in ('flatpak','apt'):
            self._settle(outcome,code)
        elif outcome and outcome.get('event')=='result' and outcome.get('success') is not True:
            self._settle(outcome,code)
        elif code in (126,127) and not self._committing and outcome is None:
            self._finish('Reddedildi' if code==127 else 'İptal edildi',
                         'Sistem yetkilendirmesi reddedildi; paket işlemi başlatılmadı.' if code==127 else
                         'Sistem yetkilendirmesi iptal edildi; paket işlemi başlatılmadı.')
        else:
            self._error('Paket işleminin tamamlandığı doğrulanmadı. Paket geçmişini ve kurulu sürümleri denetle; otomatik tekrar yapılmadı.')

    def _settle(self,event,code):
        if self._final:
            return
        kind=event.get('event')
        if kind=='review_changed':
            review=event.get('review',{})
            if code or event.get('digest')!=digest(review) or review.get('mode')!=self._mode.value:
                self._error('Güncel paket planı doğrulanamadı.')
                return
            self._busy=False;self._final=True;self._receipt_timer.stop()
            self._review=review;self._digest=event['digest'];self._issued=time.time()
            self._state='Onay bekliyor';self._output='Paket listesi değişti; hiçbir paket uygulanmadı. Yeni liste için yeniden onay gerekli.'
            self._ttl_timer.start(self._review_ttl_ms)
            text=self._output+'\n'+self.describe()
            self._record(self._state,text);self.changed.emit();self.finished.emit(text)
        elif kind=='auth_required' and not code and self._review and self._review.get('provider')=='apt':
            self._busy=False;self._final=False;self._committing=False
            self._request=None;self._nonce='';self._staged=None
            self._receipt_timer.stop()
            self._issued=time.time()
            self._state='Onay bekliyor'
            self._ttl_timer.start(self._review_ttl_ms)
            self._output=sanitize(str(event.get('text','Sistem yetkilendirmesi parola sormayabilir veya denetlenemedi; devam etmek için karttaki düğmeyle onayla.')))
            self._record(self._state,self._output);self.changed.emit();self.finished.emit(self._output)
        elif kind=='backup_failed' and not code and self._review and not requires_snapshot(self._review):
            self._busy=False;self._final=True;self._receipt_timer.stop()
            self._backup_failed=True;self._state='Yedek onayı bekliyor';self._issued=time.time()
            self._ttl_timer.start(self._review_ttl_ms)
            self._output=sanitize(str(event.get('text','Snapshot doğrulanamadı.')))
            self._record('Onay bekliyor',self._output);self.changed.emit();self.finished.emit(self._output)
        elif kind in ('result','backup_failed'):
            self.details=dict(event)
            state='Kısmen tamamlandı' if event.get('partial') is True else 'Tamamlandı' if event.get('success') is True and code==0 else 'Başarısız'
            text=str(event.get('text','Sonuç doğrulanamadı.'))
            if code and event.get('success') is True:
                text='Süreç hata koduyla çıktı; bildirilen başarı doğrulanamadı.'
            if state == 'Tamamlandı' and self._review.get('operation') == 'remove':
                text = self._run_post_remove_cleanup_and_verify(text)
            self._finish(state,text)
        else:
            self._error('Paket işçisinin sonuç kaydı geçersiz.')

    def _run_post_remove_cleanup_and_verify(self, base_text):
        """Execute approved user-scope app residual cleanup (no second confirmation) and verify remaining artifacts."""
        try:
            from .app_cleanup import execute_approved_residual_cleanup, verify_post_removal
            pkg = str(self._review.get('package') or '')
            prov = str(self._review.get('provider') or 'pacman')
            if prov == 'apt':
                return base_text
            residuals = self._meta.get('residuals') if isinstance(self._meta, dict) else None
            unused_deps = self._meta.get('unusedDependencies') if isinstance(self._meta, dict) else None
            extra_lines = []
            if isinstance(residuals, dict) and residuals.get('total_items'):
                clean_res = execute_approved_residual_cleanup(residuals)
                self.details['residual_cleanup'] = clean_res
                if clean_res.get('cleaned'):
                    sz = self._format_size(clean_res.get('freed_bytes', 0))
                    extra_lines.append(
                        f"Uygulama kalıntıları temizlendi: {len(clean_res['cleaned'])} öğe"
                        + (f" ({sz} boşaltıldı)" if sz else '') + "."
                    )
                if clean_res.get('failed'):
                    extra_lines.append(f"Bazı kalıntı yollar temizlenemedi ({len(clean_res['failed'])} öğe).")
            if pkg:
                extra_pkgs = list(self._review.get('packages') or ())[1:]
                ver = verify_post_removal(
                    pkg,
                    provider=prov,
                    extra_packages=extra_pkgs,
                    residuals=residuals,
                    unused_deps=unused_deps,
                )
                self.details['post_removal_verification'] = ver
                if ver.get('fully_clean'):
                    extra_lines.append("Kaldırma sonrası doğrulama: paket ve uygulama kalıntıları temizlendi; paylaşılan bağımlılıklar ve kişisel veriler korundu.")
                else:
                    rem_bits = []
                    if ver.get('remaining_unused_deps'):
                        rem_bits.append(f"kalan artık bağımlılıklar: {', '.join(ver['remaining_unused_deps'][:6])}")
                    if ver.get('remaining_user_paths'):
                        rem_bits.append(f"kalan kullanıcı yolları: {len(ver['remaining_user_paths'])}")
                    if rem_bits:
                        extra_lines.append("Kaldırma sonrası kalan artıkları kontrol et: " + '; '.join(rem_bits) + ".")
            if extra_lines:
                return base_text + '\n' + '\n'.join(extra_lines)
        except Exception:
            pass
        return base_text

    def _record(self,state,text):
        if self._operation_id:
            self.operationChanged.emit(self._operation_id,self._operation_name,state,text)

    def _expire_review(self):
        if self._busy or not self._review or self._state not in ('Onay bekliyor', 'Yedek onayı bekliyor'):
            return
        self._clear_pending_progress()
        self._ttl_timer.stop()
        self._final = True
        self._state = 'Süresi doldu'
        self._output = 'Paket planının onay süresi doldu. Devam etmek için yeniden kontrol et.'
        self._review = {}
        self._meta = {}
        self._digest = ''
        self._backup_status = ''
        self._backup_failed = False
        self._record(self._state, self._output)
        self.changed.emit()

    def _finish(self,state,text):
        if self._final and not self.active:
            return
        self._clear_pending_progress()
        self._ttl_timer.stop()
        self._final=True;self._busy=False;self._receipt_timer.stop()
        self._state=state;self._output=sanitize(text)
        self._review={};self._meta={};self._digest='';self._backup_status='';self._backup_failed=False
        self._staged=None;self._committing=False;self._request=None;self._nonce=''
        self._record(state,self._output)
        self.changed.emit();self.finished.emit(self._output)

    def _read_outcome(self):
        data=self._read_ledger('json',1_000_000)
        if not data:
            return None
        try:
            result=json.loads(data)
            return result if isinstance(result,dict) else None
        except ValueError:
            return None

    def _read_ledger(self,suffix,limit):
        if not re.fullmatch(r'[a-f0-9]{32}',self._nonce):
            return None
        path=Path('/run/yaver-linux')/str(os.getuid())/(self._nonce+'.'+suffix)
        try:
            self._trusted_ledger(path.parent)
            descriptor=os.open(path,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK)
            with os.fdopen(descriptor,'rb') as stream:
                info=os.fstat(stream.fileno())
                if not stat.S_ISREG(info.st_mode) or info.st_uid!=0 or info.st_gid!=os.getgid() or info.st_nlink!=1 or stat.S_IMODE(info.st_mode)!=0o640:
                    return None
                data=stream.read(limit+1)
                return data if len(data)<=limit else None
        except OSError:
            return None

    @staticmethod
    def _trusted_ledger(directory):
        for path in (directory,*directory.parents):
            info=path.lstat()
            if not stat.S_ISDIR(info.st_mode) or info.st_uid!=0 or info.st_mode&0o022:
                raise OSError('Yetkili sonuç dizini doğrulanamadı.')

    def _error(self,text):
        self._finish('Başarısız',text)

    def dismiss_result(self):
        if self.active:
            return
        self._state='';self._output='';self._percent=0
        self.changed.emit()

    @Slot()
    def reject(self):
        if self._busy or not self.active:
            return
        self._finish('Reddedildi','Paket planı reddedildi; paket değişikliği yapılmadı.')

    @Slot(result=bool)
    def cancel(self):
        if not self.active:
            return False
        if self._busy and (self._nonce or self._committing):
            self._output='Yetkili paket işlemi başladı veya yetkilendirme bekliyor. İşlem kesilmez; sistem yetkilendirme penceresinde vazgeçebilirsin.'
            self.changed.emit()
            return False
        if self._busy:
            self.worker.cancel()
        self._finish('İptal edildi','Paket işlemi iptal edildi; paket değişikliği yapılmadı.')
        return True

    def close(self):
        self._clear_pending_progress()
        self._ttl_timer.stop()
        self._receipt_timer.stop()
        if hasattr(self.worker, 'close'): self.worker.close()
        else: self.worker.cancel()
        try:
            from shiboken6 import isValid
            if isValid(self.process):
                for sig in (
                    self.process.readyReadStandardOutput,
                    self.process.readyReadStandardError,
                    self.process.errorOccurred,
                    self.process.finished,
                ):
                    try: sig.disconnect()
                    except (RuntimeError, TypeError): pass
                if self.process.state()!=QProcess.ProcessState.NotRunning:
                    self.process.kill();self.process.waitForFinished(1500)
        except Exception:
            pass
