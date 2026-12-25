"""Installed as a root-owned zip application, invoked only through pkexec.

Never import this from a model process. Passwords belong exclusively to polkit.
"""
import json
import os
import signal
import subprocess
import sys
import stat
import pwd
import tempfile
from configparser import ConfigParser, Error as ConfigError
from xml.etree import ElementTree
from pathlib import Path
from .native_alpm import Alpm, PackageError, config, trusted_system_path
from .package_policy import apply_review
from .transaction_log import checkpoint, native_snapshot_id


import hashlib
import re
import time


def _limine_conf_path(default_cfg=Path('/etc/default/limine')):
    """Resolve active limine.conf path from /etc/default/limine ESP_PATH (defaults to /boot/limine.conf)."""
    try:
        if default_cfg.is_file():
            m = re.search(r'(?m)^\s*ESP_PATH=["\']?([^"\'\n#]+)["\']?', default_cfg.read_text(encoding='utf-8', errors='replace'))
            if m:
                esp = Path(m[1].strip())
                if esp.is_absolute() and '..' not in esp.parts:
                    cand = esp / 'limine.conf'
                    if cand.is_file():
                        return cand
    except OSError:
        pass
    return Path('/boot/limine.conf')


def _verify_blake2b(file_path, expected_hex):
    """Verify Limine ENABLE_VERIFICATION=yes BLAKE2b checksum when attached as #<128-hex>."""
    if not expected_hex:
        return True
    if len(expected_hex) != 128:
        return False  # a cut checksum proves nothing
    try:
        h = hashlib.blake2b()
        with file_path.open('rb') as stream:
            while chunk := stream.read(131072):
                h.update(chunk)
        return h.hexdigest().lower() == expected_hex.lower()
    except OSError:
        return False


def _limine_has_snapshot(limine_conf, number):
    """Require the exact root snapshot and existing kernel/module boot files in one stanza.

    Supports both legacy (kernel_path) and Limine v8+ (image_path / path) keys,
    optional leading '/' in subvol=, boot()/boot(N) URIs, and ENABLE_VERIFICATION=yes
    #<blake2b> hashes (which are stripped from the filesystem path and verified).
    """
    try:
        text = limine_conf.read_text(encoding='utf-8', errors='replace')
        for stanza in re.split(r'(?m)^[ \t]*/+[^\n]+', text):
            cmdline = re.search(r'(?mi)^\s*(?:kernel_)?cmdline:\s*([^\n]+)', stanza)
            if not cmdline or not re.search(rf'(?:^|[ ,=])subvol=/?[^\s,]*\.snapshots/{number}/snapshot(?=[ ,]|$)', cmdline[1]):
                continue
            entries = re.findall(
                r'(?mi)^\s*(kernel_path|image_path|path|module_path):\s*\$?boot\([^)\n]*\):(/[^\n#\s]+)(?:#([0-9a-fA-F]{64,128}))?\s*$',
                stanza,
            )
            kinds = {'kernel' if k.lower() in ('kernel_path', 'image_path', 'path') else 'module' for k, _, _ in entries}
            if not {'kernel', 'module'}.issubset(kinds):
                continue
            ok = True
            for _, rel_path, digest_hex in entries:
                if '..' in Path(rel_path).parts:
                    ok = False
                    break
                target = limine_conf.parent / rel_path.lstrip('/')
                if not target.is_file() or target.stat().st_size <= 0:
                    ok = False
                    break
                if digest_hex and not _verify_blake2b(target, digest_hex):
                    ok = False
                    break
            if ok:
                return True
    except OSError:
        pass
    return False


def _wait_for_limine(conf,number,seconds):
    deadline=time.monotonic()+max(0.0,seconds)
    while True:
        if _limine_has_snapshot(conf,number):
            return True
        if time.monotonic()>=deadline:
            return False
        time.sleep(0.1)


def _snapshot_metadata(snapshots_dir,number,kind,paired=0):
    try:
        folder=snapshots_dir/str(number)
        if number<1 or not (folder/'snapshot').is_dir():
            return False
        data=ElementTree.fromstring((folder/'info.xml').read_bytes())
        return (data.findtext('num')==str(number) and data.findtext('type')==kind
                and (kind!='post' or data.findtext('pre_num')==str(paired)))
    except (OSError,ElementTree.ParseError):
        return False


def _root_config(path):
    return path.is_file() and bool(re.search(r'^SUBVOLUME=["\']?/["\']?\s*$',path.read_text(),re.M))


def _find_root_config(directory=Path('/etc/snapper/configs')):
    trusted_system_path(str(directory))
    matches=[]
    for path in sorted(directory.iterdir()):
        if not path.is_file() or not re.fullmatch(r'[A-Za-z0-9_.-]{1,80}',path.name):
            continue
        trusted_system_path(str(path))
        if _root_config(path):
            matches.append(path)
    if len(matches)!=1:
        raise PackageError('Kök alt birime bağlı tek bir güvenilir Snapper yapılandırması belirlenemedi.')
    return matches[0]


def _effective_hooks():
    directories=[Path('/usr/share/libalpm/hooks'),*(Path(name) for name in config('HookDir'))]
    return {p.name:p for directory in directories for p in directory.glob('*.hook')}


def _hook_action(path,required,command):
    trusted_system_path(str(path))
    raw=path.read_text()
    _,_,action=raw.partition('[Action]')
    options={re.sub(r'\s*=\s*','=',line.strip()) for line in action.splitlines() if line.strip() and not line.lstrip().startswith('#')}
    trigger=raw.split('[Action]',1)[0]
    return required.issubset(options) and all(re.search(rf'(?m)^\s*{field}\s*=\s*{re.escape(value)}\s*$',trigger)
             for field,value in [('Operation','Install'),('Operation','Upgrade'),('Operation','Remove'),('Type','Package'),('Target','*')]) and 'Exec='+command in options


def _snap_pac_hooks(hooks=None):
    """Return all active (non-/dev/null) snap-pac libalpm hooks."""
    script='/usr/share/libalpm/scripts/snap-pac'
    effective=hooks if hooks is not None else _effective_hooks()
    active=[]
    for name,path in effective.items():
        if path.resolve()==Path('/dev/null'):
            continue
        try:
            text=path.read_text(errors='replace')
        except OSError:
            continue
        if 'snap-pac' in name or script in text:
            active.append((name,path,text))
    return active


def _native_hooks(config_path):
    """Recognize an enabled snap-pac pre-snapshot hook and any post hooks to mask."""
    script='/usr/share/libalpm/scripts/snap-pac'
    native=_snap_pac_hooks()
    pre=[(name,path) for name,path,text in native if re.search(rf'(?m)^\s*Exec\s*=\s*{script} pre\s*$',text)]
    post=[(name,path) for name,path,text in native if re.search(rf'(?m)^\s*Exec\s*=\s*{script} post\s*$',text)]
    if not native:
        return {}
    trusted_system_path(script)
    installed=Path('/etc/conf.d/snapper')
    trusted_system_path(str(installed))
    names=re.search(r'^SNAPPER_CONFIGS=["\']?([^"\'\n]+)',installed.read_text(),re.M)
    if not names or config_path.name not in names[1].split():
        return {}
    options=ConfigParser(interpolation=None)
    ini=Path('/etc/snap-pac.ini')
    if ini.exists():
        trusted_system_path(str(ini))
        options.read(ini)
    if not options.getboolean(config_path.name,'snapshot',fallback=config_path.name=='root'):
        return {}
    if len(pre)!=1 or not _hook_action(pre[0][1],{'When=PreTransaction','AbortOnFail','NeedsTargets'},script+' pre'):
        raise PackageError('Yerel snapshot kancaları bulundu; işlemden önce doğrulanabilecek tek bir etkin ön kanca tespit edilemedi.')
    return {'pre':pre[0][0],'post_hooks':sorted(name for name,_ in post)}


def _snapshot_ids(folder):
    return {int(child.name) for child in folder.iterdir() if child.name.isascii() and child.name.isdecimal()}


def _native_guard(folder,conf,number_floor,number):
    if number<=number_floor or not _snapshot_metadata(folder,number,'pre'):
        return {'snapshot_id':0,'reason':'Yerel paket kancası yeni bir kök ön snapshot oluşturmadı veya kimliği belirlenemedi.'}
    limine_required=conf.is_file() or Path('/usr/bin/limine-snapper-sync').is_file()
    verified=limine_required and _wait_for_limine(conf,number,12)
    reason=''
    if limine_required and not verified:
        if not conf.is_file():
            reason=f'Ön snapshot #{number} oluşturuldu ancak Limine yapılandırma dosyası ({conf}) bulunamadı; güncelleme güvenlik nedeniyle durduruldu.'
        else:
            reason=f'Ön snapshot #{number} oluşturuldu ancak Limine kurtarma girdisi veya /boot çekirdek/initramfs dosyaları doğrulanamadı; güncelleme güvenlik nedeniyle durduruldu.'
    return {'snapshot_id':number,'snapshot_verified':True,'limine_present':limine_required,'limine_verified':verified,
            'reason':reason}


def _run_native_guard(argument):
    folder=Path(argument)
    # The transaction clears the pkexec environment before libalpm runs its
    # hooks. This entry point belongs to the hook, not to an authorized client.
    if not (os.geteuid()==0 and 'PKEXEC_UID' not in os.environ and folder.parent==Path('/run/yaver-linux') and
            re.fullmatch(r'native-[a-z0-9_]{8}',folder.name)):
        return 1
    trusted_system_path(str(folder))
    if stat.S_IMODE(folder.stat().st_mode)!=0o700:
        return 1
    state=json.loads((folder/'state.json').read_text())
    result=_native_guard(Path('/.snapshots'),_limine_conf_path(),state['floor'],native_snapshot_id(state['log'],configuration=state['configuration']))
    (folder/'pre.json').write_text(json.dumps(result))
    return int(bool(result['reason']))


def _guard_hook_name(native_pre, effective_hooks):
    """Order Yaver's PreTransaction guard AFTER both snap-pac pre AND limine-snapper-lock hooks."""
    lock_hooks = sorted(name for name in effective_hooks if 'limine-snapper-lock' in name)
    after_name = max([native_pre, *lock_hooks])
    # Libalpm runs hooks in lexical order; ensure our guard sorts strictly after both pre & lock hooks.
    candidate = '15-yaver-verify-snapshot.hook'
    if after_name >= candidate:
        candidate = after_name.removesuffix('.hook') + '.yaver-verify.hook'
    return candidate


def _mask_hooks(hookdir, hook_names):
    """Mask libalpm hooks by symlinking each name to /dev/null in a higher-priority hookdir."""
    masked=[]
    for name in sorted(set(hook_names)):
        if not name or '/' in name or '..' in name:
            continue
        target=hookdir/name
        if not target.exists() and not target.is_symlink():
            target.symlink_to('/dev/null')
            masked.append(name)
    return masked


def prepare_snapshot(adapter,executable,workspace):
    snapshots=Path('/.snapshots')
    try:
        config_path=_find_root_config()
        trusted_system_path(str(snapshots))
        mount=subprocess.run(['/usr/bin/findmnt','-n','-o','FSTYPE','--target','/'],capture_output=True,text=True,timeout=5)
        if mount.returncode or mount.stdout.strip()!='btrfs':
            return {'ok':False,'reason':'Btrfs kök alt birimi doğrulanamadı.'}
        native_info=_native_hooks(config_path)
        if isinstance(native_info,str):
            native_info={'pre':native_info,'post_hooks':[]} if native_info else {}
        effective=_effective_hooks()
        if not native_info:
            # Mask any remaining snap-pac hooks so pacman never duplicates Yaver's single pre-update snapshot.
            overlap=[name for name,_,_ in _snap_pac_hooks(effective)]
            if overlap:
                hookdir=workspace/'hooks'
                hookdir.mkdir(mode=0o700,exist_ok=True)
                _mask_hooks(hookdir,overlap)
                adapter.add_hook_dir(hookdir)
            protection=snapshot(config_path=config_path,limine_conf=_limine_conf_path())
            if protection['ok']:
                protection['post_snapshot_id']=0
                protection['after']=lambda changed: _fallback_after(
                    snapshots,protection['snapshot_id'],bool(protection.get('limine_present')),changed
                )
            return protection
        native_pre=native_info['pre']
        post_hooks=list(native_info.get('post_hooks') or [])
        floor=max(_snapshot_ids(snapshots),default=0)
        (workspace/'state.json').write_text(json.dumps({'floor':floor,'log':checkpoint(),'configuration':config_path.name}))
        hookdir=workspace/'hooks'
        hookdir.mkdir(mode=0o700,exist_ok=True)
        # Mask snap-pac post-transaction hooks so exactly ONE pre-update snapshot is created and NEVER a post snapshot.
        masked_post=_mask_hooks(hookdir,post_hooks)
        guard_name=_guard_hook_name(native_pre,effective)
        if guard_name in effective:
            raise PackageError('Snapshot doğrulama kancasının adı kullanımda.')
        (hookdir/guard_name).write_text(
            '[Trigger]\nOperation = Upgrade\nOperation = Install\nOperation = Remove\nType = Package\nTarget = *\n'
            '[Action]\nDescription = Yaver verifies the native root snapshot\nWhen = PreTransaction\n'
            f'Exec = {executable} --verify-native-snapshot {workspace}\nAbortOnFail\n')
        adapter.add_hook_dir(hookdir)
        return {'ok':True,'native':True,'scope':_scope(),'post_snapshot_id':0,'masked_post_hooks':masked_post,
                'after':lambda changed: _native_post(workspace,snapshots,changed)}
    except (OSError,ValueError,ConfigError,subprocess.TimeoutExpired) as exc:
        return {'ok':False,'reason':str(exc) if isinstance(exc,PackageError) else
                'Yerel snapshot yapılandırması doğrulanamadı; paketler uygulanmadı.'}


def _scope():
    return 'Kök snapshot yalnız kök Btrfs alt birimini kapsar. Ayrı /boot ve /home bağları bu snapshot’ın kapsamı dışındadır.'


def _native_post(workspace,folder,changed):
    try:
        pre=json.loads((workspace/'pre.json').read_text())
    except (OSError,ValueError):
        return {'reason':'Paket yazımından önce yeni yerel kök snapshot doğrulanamadı.'}
    pre['post_snapshot_id']=0
    number=pre['snapshot_id']
    if not changed or pre['reason']:
        return pre
    unexpected_post=[n for n in _snapshot_ids(folder) if n>number and _snapshot_metadata(folder,n,'post',number)]
    if unexpected_post:
        pre['reason']=f'Beklenmeyen son snapshot (#{unexpected_post[0]}) tespit edildi; güncelleme yalnızca tek bir ön snapshot oluşturmalıdır.'
    if pre['limine_present'] and not _limine_has_snapshot(_limine_conf_path(),number):
        pre['reason']='Paket kancalarından sonra Limine kurtarma girdisi doğrulanamadı.'
        pre['limine_verified']=False
    return pre


def _fallback_after(folder,number,limine_present,changed):
    """Verify no post-update snapshot was created and Limine recovery entry remains valid."""
    out={'post_snapshot_id':0}
    if not changed:
        return out
    unexpected_post=[n for n in _snapshot_ids(folder) if n>number and _snapshot_metadata(folder,n,'post',number)]
    if unexpected_post:
        out['reason']=f'Beklenmeyen son snapshot (#{unexpected_post[0]}) tespit edildi; güncelleme yalnızca tek bir ön snapshot oluşturmalıdır.'
    if limine_present and not _limine_has_snapshot(_limine_conf_path(),number):
        out['reason']='Paket kancalarından sonra Limine kurtarma girdisi doğrulanamadı.'
        out['limine_verified']=False
    return out


def snapshot(
    *,
    config_path=Path('/etc/snapper/configs/root'),
    snapshots_dir=Path('/.snapshots'),
    limine_conf=Path('/boot/limine.conf'),
    limine_sync_bin=Path('/usr/bin/limine-snapper-sync'),
    runner=None,
    verify_owner=True,
    wait_seconds=6.0,
):
    """Create and verify a pre-update Snapper root Btrfs snapshot and Limine boot entry."""
    run = runner or subprocess.run
    result_info = {
        'ok': False,
        'snapshot_id': 0,
        'config': config_path.name,
        'subvolume': '',
        'filesystem': '',
        'boot_filesystem': '',
        'home_separate': False,
        'limine_verified': False,
        'reason': '',
        'recovery_note': '',
    }
    try:
        if not config_path.is_file():
            result_info['reason'] = 'Snapper kök yapılandırması (/etc/snapper/configs/root) bulunamadı; güncelleme otomatik başlatılmadı.'
            return result_info
        if verify_owner and (config_path.stat().st_uid != 0 or config_path.stat().st_mode & 0o022):
            result_info['reason'] = 'Snapper kök yapılandırma dosyası izinleri güvenli değil; güncelleme başlatılmadı.'
            return result_info
        if not _root_config(config_path):
            result_info['reason'] = 'Snapper kök yapılandırması / alt birimine bağlı değil; güncelleme başlatılmadı.'
            return result_info

        fs = run(['/usr/bin/findmnt', '-n', '-o', 'FSTYPE,SOURCE', '/'], capture_output=True, text=True, timeout=5)
        parts = fs.stdout.strip().split(None, 1) if fs.returncode == 0 else []
        if not parts or parts[0] != 'btrfs':
            result_info['reason'] = 'Kök dosya sistemi Btrfs değil; otomatik Snapper snapshot oluşturulamadı.'
            return result_info
        result_info['filesystem'] = 'btrfs'
        if len(parts) > 1:
            m = re.search(r'\[([^\]]+)\]', parts[1])
            result_info['subvolume'] = m[1] if m else '/'

        boot_m = run(['/usr/bin/findmnt', '-n', '-o', 'FSTYPE,SOURCE', '/boot'], capture_output=True, text=True, timeout=5)
        if boot_m.returncode == 0 and boot_m.stdout.strip():
            result_info['boot_filesystem'] = boot_m.stdout.strip().split()[0]
        home_m = run(['/usr/bin/findmnt', '-n', '-o', 'FSTYPE,SOURCE', '/home'], capture_output=True, text=True, timeout=5)
        result_info['home_separate'] = (home_m.returncode == 0 and bool(home_m.stdout.strip()))

        created = run(
            ['/usr/bin/snapper', '--no-dbus', '-c', config_path.name, 'create', '--type', 'single', '--cleanup-algorithm', 'number', '--print-number', '--description', 'Yaver: onaylı sistem güncellemesi'],
            capture_output=True, text=True, timeout=90,
        )
        if created.returncode or not created.stdout.strip().isdigit():
            result_info['reason'] = 'Güncelleme öncesi Snapper kök snapshot oluşturulamadı; sistem güncellemesi başlatılmadı.'
            return result_info
        number = int(created.stdout.strip())
        result_info['snapshot_id'] = number
        snap_dir = snapshots_dir / str(number) / 'snapshot'
        info_xml = snapshots_dir / str(number) / 'info.xml'
        if number <= 0 or not snap_dir.is_dir() or not info_xml.is_file():
            result_info['reason'] = f'Snapper snapshot #{number} dosya sistemi üzerinde doğrulanamadı; güncelleme başlatılmadı.'
            return result_info
        if not _snapshot_metadata(snapshots_dir,number,'single'):
            result_info['reason'] = f'Snapper snapshot #{number} meta verisi doğrulanamadı; güncelleme başlatılmadı.'
            return result_info
        result_info['snapshot_id'] = number

        limine_present = limine_conf.is_file() or limine_sync_bin.is_file()
        result_info['limine_present']=limine_present
        if limine_present:
            verified = _wait_for_limine(limine_conf,number,wait_seconds)
            result_info['limine_verified'] = verified
            if not verified:
                result_info['reason'] = (
                    f'Snapshot #{number} oluşturuldu ancak Limine açılış kurtarma girdisi (/boot {result_info["boot_filesystem"] or "FAT32"} çekirdek eşlemesi) '
                    'doğrulanamadı; çekirdek/boot uyumsuzluğu riski nedeniyle güncelleme otomatik başlatılmadı.'
                )
                return result_info

        result_info.update(ok=True,snapshot_verified=True,scope=_scope())
        sub_label = result_info['subvolume'] or '/'
        scope_notes = []
        if result_info['boot_filesystem'] == 'vfat':
            scope_notes.append('/boot ayrı FAT32 bölümüdür ve kök snapshot kapsamı dışındadır')
        if result_info['home_separate']:
            scope_notes.append('/home ayrı alt birimdir ve kök snapshot ev verisini kapsamaz')
        scope_text = (' (' + '; '.join(scope_notes) + ').') if scope_notes else '.'
        limine_text = (
            f'Limine Snapshots menüsünde #{number} girdisi doğrulandı; açılış sorunu olursa bu snapshot’tan geçici olarak açabilir, '
            'kalıcı geri yükleme (rollback) için ayrı açık onay verebilirsin'
            if result_info['limine_verified'] else
            f'Kök snapshot #{number} ({sub_label}) doğrulandı'
        )
        result_info['recovery_note'] = f'Snapshot #{number} ({sub_label}) oluşturuldu. {limine_text}{scope_text}'
        return result_info
    except (OSError, subprocess.TimeoutExpired):
        result_info['reason'] = 'Snapshot veya Limine doğrulama komutu tamamlanamadı; güncelleme otomatik başlatılmadı.'
        return result_info


def main():
    os.umask(0o077)
    if sys.argv[1:]==['--check']:
        print('Yaver package helper protocol 2');return 0
    if len(sys.argv)==3 and sys.argv[1]=='--verify-native-snapshot':
        return _run_native_guard(sys.argv[2])
    if sys.argv[1:]:return 1
    if os.geteuid()!=0 or not os.environ.get('PKEXEC_UID','').isdigit():return 1
    uid=int(os.environ['PKEXEC_UID'])
    if uid==0:return 1
    gid=pwd.getpwuid(uid).pw_gid
    # The installed application and all parents must be immutable to the caller.
    executable=Path(sys.argv[0]).resolve()
    for path in (executable,*executable.parents):
        metadata=path.stat()
        if metadata.st_uid!=0 or metadata.st_mode&0o022:return 1
    os.environ.clear()
    os.environ.update(PATH='/usr/bin:/bin',LC_ALL='C.UTF-8',HOME='/root')
    raw=sys.stdin.buffer.readline(1_000_001)
    if len(raw)>1_000_000:return 1
    request=json.loads(raw)
    nonce=request.get('nonce','')
    import re
    if not re.fullmatch(r'[a-f0-9]{32}',nonce):return 1
    ledger=Path('/run/yaver-linux');ledger.mkdir(exist_ok=True,mode=0o711);trusted_system_path(str(ledger));ledger.chmod(0o711)
    directory=ledger/str(uid)
    directory.mkdir(exist_ok=True,mode=0o710)
    metadata=directory.lstat()
    if not stat.S_ISDIR(metadata.st_mode) or metadata.st_uid!=0 or metadata.st_mode&0o022:return 1
    os.chown(directory,-1,gid)
    directory.chmod(0o710)
    result_file=directory/(nonce+'.json')
    # Keep the public name absent until the final receipt is complete.
    temporary=directory/(nonce+'.pending')
    if os.path.lexists(result_file):return 1
    descriptor=os.open(temporary,os.O_WRONLY|os.O_CREAT|os.O_EXCL|os.O_NOFOLLOW,0o600)
    # QProcess may disappear with the UI. A detached child finishes the locked
    # transaction; killing the waiting parent cannot interrupt package writes.
    parent_pid=os.getpid();child=os.fork()
    if child:
        os.close(descriptor)
        _,status=os.waitpid(child,0)
        return os.waitstatus_to_exitcode(status)
    os.setsid()
    signal.signal(signal.SIGHUP,signal.SIG_IGN)
    events_fd=os.dup(sys.stdout.fileno());os.set_blocking(events_fd,False)
    # Hook/script output must never depend on the lifetime of the GUI pipe.
    # Only bounded protocol events go to that pipe; raw child output is discarded.
    sink=os.open('/dev/null',os.O_WRONLY)
    os.dup2(sink,1);os.dup2(sink,2);os.close(sink)
    outcome={'event':'result','success':False,'text':'Paket işleminin sonucu belirsiz; otomatik tekrar yapılmadı.'}
    active=directory/(nonce+'.active')
    with active.open('x',encoding='ascii') as marker:
        marker.write(str(os.getpid()))
        os.fchown(marker.fileno(),-1,gid)
        os.fchmod(marker.fileno(),0o640)
    def emit(event):
        nonlocal outcome
        if event.get('event') in ('result','review_changed','backup_failed'):outcome=event
        # A single PIPE_BUF write cannot leave a truncated protocol record.
        packet=(json.dumps(event,ensure_ascii=False)+'\n').encode()
        if len(packet)<=4096:
            try:os.write(events_fd,packet)
            except OSError:pass
    adapter=None;code=0
    try:
        adapter=Alpm(progress=lambda kind,name,percent:emit({'event':'progress','stage':kind,'package':name,'percent':percent}))
        with tempfile.TemporaryDirectory(prefix='native-',dir=ledger) as workspace:
            apply_review(adapter,request,lambda:prepare_snapshot(adapter,executable,Path(workspace)),
                         emit,guard=lambda:os.getppid()==parent_pid)
    except Exception as exc:
        code=1
        emit({'event':'result','success':False,'text':str(exc) if isinstance(exc,PackageError) else 'Paket işlemi durdu; sonuç yeniden kontrol edilmeli.'})
    finally:
        try:
            if adapter:adapter.close()
        except Exception:
            code=1
            outcome={'event':'result','success':False,'partial':bool(outcome.get('updated')),
                     'text':'Paket sistemi kapanışı doğrulanamadı. Paket geçmişini ve kurulu sürümleri denetle.'}
        with os.fdopen(descriptor,'w',encoding='utf-8') as receipt:
            json.dump(dict(outcome,protocol=2,exit_code=code,worker_pid=os.getpid()),receipt,ensure_ascii=False)
            receipt.flush()
            os.fsync(receipt.fileno())
            os.fchown(receipt.fileno(),-1,gid)
            os.fchmod(receipt.fileno(),0o640)
        os.link(temporary,result_file)
        temporary.unlink()
        active.unlink()
        os.close(events_fd)
    os._exit(code)


if __name__=='__main__':raise SystemExit(main())
