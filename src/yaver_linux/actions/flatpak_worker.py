"""Optional libflatpak transactions. No added remotes and no shell commands.

Preview aborts at ready-pre-auth. Execution compares every resolved commit at
the same signal, before authentication or deployment. Flatpak owns polkit.
"""
import json
import os
import re
import sys
import time
from .native_alpm import PackageError,digest


def validate(operation,package,mode,scope):
    if operation not in ('install','remove','update') or mode not in ('Root','Sadece Öneri') or scope not in ('user','system'):
        raise PackageError('Flatpak işlem kapsamı geçersiz.')
    if operation!='update' and not re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]*(?:\.[A-Za-z0-9_-]+){2,}',package):
        raise PackageError('Tam Flatpak uygulama kimliği gerekli.')


def transact(operation,package,mode,scope='user',request=None,emit=lambda event:None,api=None):
    started=time.monotonic()
    validate(operation,package,mode,scope)
    if request is not None:
        if mode=='Sadece Öneri':raise PackageError('Sadece Öneri modunda Flatpak değişikliği çalışmaz.')
        if set(request)!={'review','digest','issued','nonce','backup_override'} or request['digest']!=digest(request['review']):raise PackageError('Flatpak onay planı değişti.')
        if not 0<=time.time()-request['issued']<=120:raise PackageError('Flatpak onayı eskidi.')
    if api is None:
        try:
            import gi
            gi.require_version('Flatpak','1.0')
            from gi.repository import Flatpak
            api=Flatpak
        except (ImportError,ValueError):raise PackageError('Flatpak ve sistem PyGObject desteği hazır değil; işlem çalıştırılmadı.') from None
    installation=api.Installation.new_user(None) if scope=='user' else api.Installation.new_system(None)
    installed={ref.format_ref():ref.get_commit() for ref in installation.list_installed_refs(None)}
    transaction=api.Transaction.new_for_installation(installation,None)
    transaction.connect('add-new-remote',lambda *args:False)
    remotes={remote.get_name():remote for remote in installation.list_remotes(None)}
    if operation=='install':
        remote=remotes.get('flathub')
        if not remote or remote.get_disabled() or not remote.get_gpg_verify():raise PackageError('Bu kapsamda imzası doğrulanan mevcut Flathub kaynağı yok. Yeni kaynak eklenmedi.')
        transaction.add_install('flathub',package,None)
    elif operation=='remove':
        matches=[ref for ref in installed if ref.startswith('app/'+package+'/')]
        if len(matches)!=1:raise PackageError('Kurulu Flatpak hedefi yok veya birden fazla dal var; tam kimliği doğrula.')
        transaction.add_uninstall(matches[0])
    else:
        for ref in installed:transaction.add_update(ref,None,None)
    captured={};rejected=[]
    def ready(tx,authenticated=False):
        try:
            changes=[]
            for op in tx.get_operations():
                ref=op.get_ref();parts=ref.split('/')
                if len(parts)!=4 or parts[0] not in ('app','runtime'):raise PackageError('Flatpak hedefi doğrulanamadı.')
                kind=op.get_operation_type()
                removal=kind==api.TransactionOperationType.UNINSTALL
                remote_name=op.get_remote() or ''
                if not removal:
                    remote=remotes.get(remote_name)
                    if not remote or not remote.get_gpg_verify():raise PackageError('İmzasız veya bilinmeyen Flatpak kaynağı reddedildi.')
                commit='' if removal else op.get_commit()
                if not removal and not re.fullmatch(r'[a-f0-9]{64}',commit or ''):raise PackageError('Flatpak commit kimliği doğrulanamadı.')
                if not removal and installed.get(ref)==commit:continue
                changes.append({'name':parts[1],'ref':ref,'old':installed.get(ref,''),'new':commit,'source':remote_name+' · '+scope,
                                'operation':'remove' if removal else 'install','download':int(op.get_download_size()),'installed_size':int(op.get_installed_size())})
            review={'operation':operation,'package':package,'mode':mode,'changes':sorted(changes,key=lambda row:row['ref']),
                    'risk':2,'backup_note':'Flatpak uygulama verileri silinmez. Sistem snapshot kapsamı ve bağımsız yedek ayrı konulardır.',
                    'provider':'flatpak','scope':scope}
            captured.update(review=review,digest=digest(review))
            if request is None:return False
            if review!=request['review']:
                emit(dict(event='review_changed',**captured));return False
            if authenticated:emit({'event':'committing','text':'Onaylanan Flatpak commit’leri uygulanıyor.'})
            return True
        except PackageError as exc:rejected.append(str(exc));return False
    try:transaction.connect('ready-pre-auth',lambda tx:ready(tx,False))
    except (TypeError,ValueError):raise PackageError('Flatpak sürümü onay öncesi güvenli çözümleme desteklemiyor.') from None
    if request is not None:transaction.connect('ready',lambda tx:ready(tx,True))
    def progress(tx,op,progress):
        progress.connect('changed',lambda value:emit({'event':'progress','package':op.get_ref(),'percent':value.get_progress()}))
    transaction.connect('new-operation',progress)
    try:completed=transaction.run(None)
    except Exception:
        if rejected:raise PackageError(rejected[0]) from None
        if not captured:raise PackageError('Flatpak kaynak veya bağımlılık çözümlemesi tamamlanamadı.') from None
        completed=False
    if rejected:raise PackageError(rejected[0])
    if not captured:raise PackageError('Flatpak işlem planı hazırlanamadı.')
    if request is None:return captured
    if captured['review']!=request['review']:return captured
    emit({'event':'verifying','text':'Kurulu Flatpak sürümleri doğrulanıyor.'})
    installation.drop_caches(None)
    current={ref.format_ref():ref.get_commit() for ref in installation.list_installed_refs(None)}
    changes=captured['review']['changes']
    matched=[row for row in changes if current.get(row['ref'],'')==row['new']]
    altered=[row for row in changes if current.get(row['ref'],'')!=row['old']]
    success=bool(completed and len(matched)==len(changes))
    partial=bool(not success and altered)
    updated=sum(bool(row['old'] and row['new']) for row in matched)
    headline=('Flatpak işlemi tamamlandı.' if success else 'Flatpak işlemi kısmen tamamlandı.' if partial else
              'Flatpak işlemi tamamlanamadı; onaylanan hedeflerde değişiklik görülmedi.')
    duration=time.monotonic()-started
    rows=[dict(row,observed=current.get(row['ref'],'')) for row in changes]
    lines=[headline,f'Güncellenen paket: {updated}. Doğrulanan değişiklik: {len(matched)}/{len(changes)}. İşlem süresi: {duration:.1f} sn.']
    lines.extend(f"• {row['name']}: {row['old'][:12] or 'kurulu değildi'} → {current.get(row['ref'],'')[:12] or 'kaldırıldı'}" for row in altered[:30])
    if not success:
        lines.append('Uygulama izinlerini ve kurulu Flatpak sürümlerini denetle. Otomatik tekrar yapılmadı.')
    emit(dict(event='result',success=success,partial=partial,text='\n'.join(lines),
              updated=updated,duration=round(duration,2),changes=rows))
    return captured


def main():
    if os.geteuid()==0:return 1
    try:
        line=sys.stdin.readline(1_000_001)
        if len(line)>1_000_000:raise PackageError('Flatpak isteği çok büyük.')
        request=json.loads(line);review=request['review']
        transact(review['operation'],review['package'],review['mode'],review['scope'],request,
                 lambda event:print(json.dumps(event,ensure_ascii=False),flush=True))
        return 0
    except Exception as exc:
        print(json.dumps({'event':'result','success':False,'text':str(exc) if isinstance(exc,PackageError) else 'Flatpak işlemi tamamlanamadı.'},ensure_ascii=False),flush=True)
        return 1


if __name__=='__main__':raise SystemExit(main())
