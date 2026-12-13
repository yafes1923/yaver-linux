"""Shared closed transaction policy, independent of Qt and authentication UI."""
import re
import time

from .native_alpm import Alpm, PackageError, digest

CRITICAL=('linux','kernel','limine','grub','systemd','mkinitcpio','dracut','mesa','vulkan',
          'nvidia','amd-ucode','intel-ucode','btrfs-progs','cryptsetup','lvm2','pacman','glibc','sudo','polkit',
          'base','filesystem','bash','coreutils','util-linux','shadow','pam','dbus','gnupg','gpgme','openssl',
          'archlinux-keyring','cachyos-keyring','ca-certificates',
          'plasma-workspace','kwin','sddm')

_PKG_NAME_RE = re.compile(r'[a-z0-9][a-z0-9@._+\-]{0,79}')


def is_critical_package_name(name):
    base = str(name or '').strip().removeprefix('lib32-')
    return bool(base) and any(base == c or base.startswith(c + '-') for c in CRITICAL)


def is_routine_polkit_package_review(review, meta=None, *, mode_value='Root', backup_failed=False):
    """Return True when an explicit Root-mode pacman request can proceed directly to OS Polkit.

    Security invariants preserved:
    - Advice mode ALWAYS fails closed (False).
    - Missing/failed snapshot protection (`backup_failed`) ALWAYS requires explicit confirmation (False).
    - Non-pacman providers without mandatory OS Polkit (e.g. user-scope Flatpak) keep explicit confirmation (False).
    - Critical system package removals (`risk >= 3`), expanded-scope installs that remove existing packages,
      or empty/ambiguous change sets ALWAYS preserve explicit Yaver confirmation (False).
    - Routine scoped pacman installs, removals, and snapshot-protected system updates show an informative
      execution preview (scope, dependencies, risks, recovery protection) and proceed directly to Polkit.
    """
    if mode_value != 'Root' or backup_failed or not isinstance(review, dict):
        return False
    if review.get('mode') != 'Root':
        return False
    provider = str(review.get('provider') or 'pacman').strip().lower()
    if provider != 'pacman':
        return False
    changes = review.get('changes') or []
    if not isinstance(changes, list) or not changes:
        return False
    op = str(review.get('operation') or '').strip().lower()
    risk = int(review.get('risk', 3) or 3)
    if op == 'update':
        # Mandatory pre-update Btrfs/Snapper/Limine snapshot verification is enforced before commit
        # inside management-helper, and OS Polkit auth_admin is always required.
        return True
    if op == 'install':
        # Block direct Polkit if installing unexpectedly removes existing packages or touches critical base packages.
        if any(str(c.get('operation') or '') == 'remove' for c in changes if isinstance(c, dict)):
            return False
        return risk < 3
    if op == 'remove':
        # Removing critical system/kernel/HoldPkg/secret-service packages ALWAYS preserves explicit confirmation.
        return risk < 3
    return False


def critical(changes):
    return any(is_critical_package_name(row['name']) for row in changes)


def assess_package_risk(
    package,
    *,
    operation='remove',
    metadata=None,
    required_by=(),
    hold_pkgs=(),
):
    """Operation-aware package risk assessment based on metadata, reverse deps, and critical-system protection.

    Never blocks a package merely because its name contains a broad substring like 'keyring'.
    Instead evaluates actual system criticality, signing-keyring/core-OS role, secret-service
    daemon capability (`org.freedesktop.secrets`), HoldPkg status, and reverse dependencies.
    """
    pkg = str(package or '').strip()
    meta = metadata if isinstance(metadata, dict) else {}
    req_by = [str(p).strip() for p in (required_by or ()) if str(p).strip()]
    holds = {str(p).strip() for p in (hold_pkgs or ()) if str(p).strip()}
    provides = {str(p).strip().split('=', 1)[0].lower() for p in (meta.get('provides') or ()) if str(p).strip()}
    groups = {str(g).strip().lower() for g in (meta.get('groups') or ()) if str(g).strip()}

    critical_system = is_critical_package_name(pkg) or bool(groups & {'base', 'base-devel'})
    critical_dependents = [dep for dep in req_by if is_critical_package_name(dep)]
    secret_service_provider = 'org.freedesktop.secrets' in provides
    blocked = bool(operation == 'remove' and pkg in holds)

    reasons = []
    risk = 2
    if blocked:
        risk = 3
        reasons.append(f"'{pkg}' korunan temel paket (HoldPkg) olduğu için kaldırılamaz.")
    if critical_system:
        risk = 3
        reasons.append(f"'{pkg}' kritik sistem, çekirdek, sürücü veya dağıtım imza paketi kapsamındadır.")
    if critical_dependents:
        risk = 3
        reasons.append(f"Kritik sistem paketleri bu pakete bağımlı: {', '.join(critical_dependents[:6])}.")
    if secret_service_provider and operation == 'remove':
        risk = 3
        reasons.append(f"'{pkg}' sistem gizli veri/anahtarlık servisini (org.freedesktop.secrets) sağlıyor; kaldırılması kayıtlı uygulama oturumlarını etkileyebilir.")
    if req_by and not critical_dependents and operation == 'remove':
        reasons.append(f"Diğer kurulu paketler bu pakete bağımlı: {', '.join(req_by[:8])}.")

    return {
        'package': pkg,
        'operation': operation,
        'risk': risk,
        'blocked': blocked,
        'critical_system': critical_system,
        'secret_service_provider': secret_service_provider,
        'required_by': req_by,
        'critical_dependents': critical_dependents,
        'reasons': reasons,
    }


def request_valid(operation,package,mode,packages=None):
    if operation not in ('install','remove','update') or mode not in ('Root','Sadece Öneri'):
        raise PackageError('İşlem veya çalışma modu geçersiz.')
    if operation=='update':
        if package or packages:raise PackageError('Tam sistem güncellemesinde tek paket hedefi verilmez.')
    else:
        if not _PKG_NAME_RE.fullmatch(package):
            raise PackageError('Paket adı geçersiz; komut veya seçenek kabul edilmez.')
        if packages is not None:
            if operation!='remove' or not isinstance(packages,(list,tuple)) or not (1<=len(packages)<=30):
                raise PackageError('Çoklu paket listesi yalnızca kaldırma işleminde (1–30 paket) kullanılabilir.')
            seen=set()
            for item in packages:
                if not isinstance(item,str) or not _PKG_NAME_RE.fullmatch(item) or item in seen:
                    raise PackageError('Çoklu paket listesindeki paket adı geçersiz veya yineleniyor.')
                seen.add(item)
            if packages[0]!=package:
                raise PackageError('Birincil paket adı çoklu paket listesiyle uyuşmuyor.')


def make_review(operation,package,mode,changes,packages=None):
    extra = list(packages) if (packages and len(packages) > 1) else None
    request_valid(operation,package,mode,packages=extra)
    if len(changes)>2000:raise PackageError('Paket işlem boyutu sınırı aşıldı.')
    review={'operation':operation,'package':package,'mode':mode,'changes':changes,
            'risk':3 if critical(changes) else 2,
            'backup_note':'Sistem güncellemesi için Btrfs/Snapper kök koruması doğrulanır. Desteklenen yerel kanca varsa mevcut snapshot çifti kullanılır. Limine kurtarma girdisi kurulu entegrasyonda denetlenir. Ayrı bağlanan /boot ve /home kök snapshot kapsamı dışındadır.'}
    if extra:
        review['packages']=extra
    return review


def requires_snapshot(review):
    return (review.get('provider')!='flatpak' and
            (review['operation']=='update' or any(row['old'] and row['new'] and row['old']!=row['new']
                                                 for row in review['changes'])))


def apply_review(adapter,request,backup,emit,clock=time.time,guard=lambda:True):
    """Adapter owns the lock until close. Changed plans never reach commit."""
    if set(request)!={'review','digest','issued','nonce','backup_override'}:raise PackageError('İşlem protokolü geçersiz.')
    review=request['review']
    allowed_keys={'operation','package','mode','changes','risk','backup_note'}
    if not (set(review)==allowed_keys or set(review)==(allowed_keys|{'packages'})):raise PackageError('Onay planı geçersiz.')
    extra_packages=review.get('packages')
    request_valid(review['operation'],review['package'],review['mode'],packages=extra_packages)
    if review['mode']=='Sadece Öneri':raise PackageError('Sadece Öneri modunda paket işlemi çalışmaz.')
    if type(request['issued']) not in (float,int) or not 0<=clock()-request['issued']<=120:raise PackageError('İşlem onayının süresi doldu.')
    if type(request['backup_override']) is not bool or not re.fullmatch(r'[a-f0-9]{32}',request['nonce']):raise PackageError('Onay kaydı geçersiz.')
    if request['digest']!=digest(review):raise PackageError('Onaylanan plan değişti; yeniden onay gerekli.')
    if not guard():raise PackageError('İşlem onayı iptal edildi; paketler uygulanmadı.')
    if review['operation'] in ('install','update'):adapter.refresh()
    recurse = bool(review['operation'] == 'remove' and len(review.get('changes') or ()) > 1)
    try:
        if extra_packages:
            prepared = adapter.prepare(review['operation'], review['package'], locked=True, recursive_remove=recurse, extra_packages=extra_packages)
        elif recurse:
            prepared = adapter.prepare(review['operation'], review['package'], locked=True, recursive_remove=recurse)
        else:
            prepared = adapter.prepare(review['operation'], review['package'], locked=True)
    except TypeError:
        prepared = adapter.prepare(review['operation'], review['package'], locked=True)
    current=make_review(review['operation'],review['package'],review['mode'],prepared,packages=extra_packages)
    if current!=review:
        emit({'event':'review_changed','review':current,'digest':digest(current)})
        return 'changed'
    if current['risk']==3 and current['mode']!='Root':raise PackageError('Kernel, sürücü veya temel sistem paketi değişiyor; Root modu ve yeni açık onay gerekli.')
    if not 0<=clock()-request['issued']<=120:raise PackageError('İşlem onayının süresi doldu; paketler uygulanmadı.')
    if not guard():raise PackageError('İşlem onayı iptal edildi; paketler uygulanmadı.')
    if not current['changes']:
        emit({'event':'result','success':True,'text':'Paketler zaten güncel; değişiklik yapılmadı.'})
        return 'unchanged'
    transaction_started=time.monotonic()
    emit({'event':'verifying','text':'Güncelleme öncesi koruma denetleniyor.'})
    raw_backup=backup()
    backup_info=raw_backup if isinstance(raw_backup,dict) else {'ok':bool(raw_backup)}
    protected=bool(backup_info.get('ok'))
    if not protected and (requires_snapshot(current) or not request['backup_override']):
        fail_text=backup_info.get('reason') or 'Kök snapshot veya kurtarma önkoşulu doğrulanamadı. Paket işlemi başlatılmadı.'
        emit({'event':'backup_failed','text':fail_text,'snapshot_id':backup_info.get('snapshot_id',0),'limine_verified':bool(backup_info.get('limine_verified'))})
        return 'backup_failed'
    if protected and backup_info.get('snapshot_id'):
        emit({'event':'snapshot_verified','snapshot_id':backup_info['snapshot_id'],'subvolume':backup_info.get('subvolume','/'),
              'limine_verified':bool(backup_info.get('limine_verified')),
              'text':backup_info.get('recovery_note') or f"Güncelleme öncesi snapshot #{backup_info['snapshot_id']} doğrulandı."})
    if not guard():raise PackageError('İşlem onayı iptal edildi; paketler uygulanmadı.')
    if not 0<=clock()-request['issued']<=120:raise PackageError('İşlem onayının süresi doldu; paketler uygulanmadı.')
    emit({'event':'committing','text':'Onaylanan paket işlemi başlatıldı. Güvenli tamamlanma bekleniyor.'})
    if not isinstance(adapter,Alpm):
        adapter.commit()
        if not adapter.verify(current['changes']):
            raise PackageError('İşlem sonucu doğrulanamadı; otomatik tekrar veya geri alma yapılmadı.')
        detail=backup_info.get('recovery_note','')
        emit({'event':'result','success':True,'text':'Paket işlemi tamamlandı ve kurulu sürümler doğrulandı. '+detail,
              'snapshot_id':backup_info.get('snapshot_id',0),'limine_verified':bool(backup_info.get('limine_verified'))})
        return 'completed'
    result=collect_package_result(adapter,current,backup_info,emit,transaction_started)
    return 'completed' if result['success'] else 'partial' if result['partial'] else 'failed'


def collect_package_result(adapter,review,protection,emit,started):
    """Read installed versions and the transaction's own hook output after commit returns."""
    from .transaction_log import TransactionLog
    with TransactionLog() as transaction:
        error=''
        try:
            adapter.commit()
        except PackageError as exc:
            error=str(exc)
        emit({'event':'verifying','text':'Kurulu sürümler ve paket kancaları denetleniyor.'})
        events=transaction.read()
    versions=adapter.observed_versions(review['changes'])
    result=package_result(review,protection,versions,events,error,time.monotonic()-started)
    emit(result)
    return result


def _translate_alpm_error(error, protection=None):
    """Turn raw English libalpm errors into clear Turkish root-cause explanations while preserving technical detail."""
    raw = str(error or '').strip()
    if not raw:
        return '', ''
    low = raw.lower()
    reason = str((protection or {}).get('reason') or '').strip()
    if 'failed to run transaction hooks' in low:
        if reason:
            summary = f'İşlem öncesi güvenlik doğrulaması başarısız olduğu için güncelleme paketlere dokunulmadan durduruldu: {reason}'
        else:
            summary = 'Paket işlem kancalarından biri hata verdiği için güncelleme durduruldu.'
        return summary, raw
    translations = (
        ('could not satisfy dependencies', 'Paket bağımlılıkları karşılanamadı; uyumlu sürümler bulunamadığı için işlem durduruldu.'),
        ('conflicting files', 'Diskte çakışan sistem dosyaları tespit edildiği için paket işlemi durduruldu.'),
        ('failed to retrieve some files', 'Bazı paket dosyaları depodan indirilemedi; internet bağlantısını veya depo yansılarını kontrol et.'),
        ('invalid or corrupted package', 'İndirilen bir paket dosyası bozuk veya imza doğrulamasından geçemedi; güvenlik için işlem durduruldu.'),
        ('unable to lock database', 'Paket veritabanı başka bir işlem tarafından kilitli (/var/lib/pacman/db.lck); işlem başlatılmadı.'),
        ('not enough free disk space', 'Diskte yeterli boş alan olmadığı için paket işlemi durduruldu.'),
        ('transaction preparation failed', 'Paket işlem planı hazırlanamadı; çakışma veya bağımlılık sorunu olabilir.'),
    )
    for needle, tr_text in translations:
        if needle in low:
            return tr_text, raw
    return raw, ''


def package_result(review,protection,versions,events,error='',duration=0):
    changes=review['changes']
    verified=[row for row in changes if versions.get(row['name'])==row['new']]
    altered=[row for row in changes if row['name'] in versions and versions[row['name']]!=row['old']]
    snapshot_check=protection.get('after')
    if snapshot_check:
        protection={**protection,**snapshot_check(bool(altered))}
    pre=protection.get('snapshot_id',0)
    post=protection.get('post_snapshot_id',0)
    warnings=list(events['warnings'])
    if protection.get('reason'):
        warnings.append(protection['reason'])
    if protection.get('ok') and not protection.get('after') and not pre:
        warnings.append('Snapshot kimliği alınamadı.')
    if not events['completed']:
        warnings.append('Paket işlem günlüğünde tamamlanma kaydı doğrulanamadı.')
    success=(not error and len(verified)==len(changes) and events['completed']
             and not events['hook_failed'] and not protection.get('reason'))
    partial=not success and bool(altered)
    pending=len(changes)-len(verified)
    headline=('Paket işlemi başarıyla tamamlandı.' if success else
              'Paket işlemi kısmen tamamlandı.' if partial else 'Paket işlemi başarısız oldu.')
    updated=sum(bool(row['old'] and row['new'] and row['old']!=row['new']) for row in verified)
    lines=[headline,f'Güncellenen paket: {updated}. Doğrulanan değişiklik: {len(verified)}/{len(changes)}. İşlem süresi: {duration:.1f} sn.']
    tr_error, tech_error = _translate_alpm_error(error, protection)
    if tr_error:
        lines.append(f'Neden: {tr_error}')
    def version_line(row):
        return f"• {row['name']}: {row['old'] or 'kurulu değildi'} → {versions[row['name']] or 'kaldırıldı'}"
    lines.extend(version_line(row) for row in altered[:30])
    if len(altered)>30:
        lines.append(f'+ {len(altered)-30} değişiklik. Tam liste İşlem Kayıtları’nda.')
    if pending:
        lines.append(f'Onaylanan sürüme ulaşmayan paket: {pending}.')
    if pre:
        lines.append(f"Ön snapshot #{pre} ({'yerel' if protection.get('native') else 'Yaver'}, "
                     +('doğrulandı).' if protection.get('snapshot_verified',protection.get('ok')) else 'doğrulanamadı).'))
    if post:
        lines.append(f'Son snapshot #{post} ve ön snapshot ile eşleşmesi doğrulandı.')
    if protection.get('limine_present') or protection.get('limine_verified'):
        lines.append('Limine kurtarma girdisi ve çekirdek dosyaları doğrulandı.' if protection.get('limine_verified')
                     else 'Limine kurtarma girdisi doğrulanamadı.')
    if protection.get('scope'):
        lines.append(protection['scope'])
    if events['reboot']:
        lines.append('Sistem yeniden başlatmayı önerdi.')
    if not altered and not success:
        lines.append('Onaylanan paketlerde kurulu sürüm değişikliği görülmedi.')
    for warning in dict.fromkeys(warnings):
        if tr_error and warning in tr_error:
            continue
        lines.append('Uyarı • ' + warning)
    if tech_error:
        lines.append(f'Teknik hata çıktısı: {tech_error}')
    if not success:
        lines.append('İşlem Kayıtları’nı ve paket yöneticisi günlüğünü incele. Otomatik tekrar veya geri alma yapılmadı.')
    return {'event':'result','success':success,'partial':partial,'text':'\n'.join(lines),
            'snapshot_id':pre,'post_snapshot_id':post,'limine_verified':bool(protection.get('limine_verified')),
            'updated':updated,'duration':round(duration,2),'execution_duration':round(duration,2),'reboot_recommended':events['reboot'],
            'technical_error':tech_error,'warnings':warnings,
            'changes':[{**row,'observed':versions.get(row['name'])} for row in changes]}
