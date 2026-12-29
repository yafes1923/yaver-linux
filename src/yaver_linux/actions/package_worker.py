"""Unprivileged metadata preview; no system DB refresh, package download or commit."""
import json
import sys
from pathlib import Path
import os
import signal
import subprocess
import tempfile
from .native_alpm import Alpm, YAVER_HELPER_PACKAGE, PackageError, check_helper_repository, digest
from .package_policy import make_review
from ..security import require_normal_user


import platform
import re


def _inspect_package_meta(adapter, operation, package, changes):
    """Collect strictly verified, read-only presentation metadata from an open Alpm adapter."""
    try:
        os_rel = platform.freedesktop_os_release()
        distro = str(os_rel.get('NAME') or os_rel.get('PRETTY_NAME') or 'Linux').strip()
    except OSError:
        distro = 'Linux'
    meta = {
        'distro': distro,
        'manager': 'pacman',
        'operation': operation,
        'package': package,
        'installed': False,
        'installedVersion': '',
        'targetVersion': '',
        'repo': '',
        'targetDownload': 0,
        'dependencyDownload': 0,
        'upgradeDownload': 0,
        'totalDownload': sum(max(0, int(r.get('download', 0) or 0)) for r in changes),
        'dependencyCount': 0,
        'upgradeCount': 0,
        'removeCount': 0,
        'requiresAuth': True,
        'targetInChanges': False,
        'updateAvailable': False,
        'alreadyInstalledShortCircuit': False,
    }
    if package and adapter is not None and getattr(adapter, 'handle', None):
        local = adapter.lib.alpm_get_localdb(adapter.handle)
        local_pkg = adapter.lib.alpm_db_get_pkg(local, package.encode())
        if local_pkg:
            meta['installed'] = True
            meta['installedVersion'] = adapter.lib.alpm_pkg_get_version(local_pkg).decode('utf-8', 'replace')
        target_row = next((r for r in changes if r.get('name') == package), None)
        if target_row:
            meta['targetInChanges'] = True
            meta['targetVersion'] = target_row.get('new') or target_row.get('old') or ''
            meta['repo'] = target_row.get('source') or ''
            meta['targetDownload'] = max(0, int(target_row.get('download', 0) or 0))
        else:
            # Target already installed and up-to-date: read exact version/repo from syncdb if available
            for db in getattr(adapter, 'install_databases', getattr(adapter, 'databases', [])):
                pkg_ptr = adapter.lib.alpm_db_get_pkg(db, package.encode())
                if pkg_ptr:
                    meta['repo'] = adapter.lib.alpm_db_get_name(db).decode('utf-8', 'replace')
                    meta['targetVersion'] = adapter.lib.alpm_pkg_get_version(pkg_ptr).decode('utf-8', 'replace')
                    break
            if not meta['targetVersion'] and meta['installedVersion']:
                meta['targetVersion'] = meta['installedVersion']
                meta['repo'] = meta['repo'] or 'local'
    for r in changes:
        name = r.get('name', '')
        dl = max(0, int(r.get('download', 0) or 0))
        if package and name == package:
            continue
        if r.get('operation') == 'remove':
            meta['removeCount'] += 1
        elif not r.get('old'):
            meta['dependencyCount'] += 1
            meta['dependencyDownload'] += dl
        elif r.get('old') != r.get('new'):
            meta['upgradeCount'] += 1
            meta['upgradeDownload'] += dl
    return meta


def installed_native_version(package):
    """Read the exact installed identity before refreshing any repository."""
    distribution = platform.freedesktop_os_release()
    if not ({distribution.get('ID', ''), *distribution.get('ID_LIKE', '').split()} & {'arch', 'cachyos'}):
        return ''
    result = subprocess.run(
        ['/usr/bin/pacman', '--query', '--', package], capture_output=True, text=True,
        timeout=2, env={'PATH': '/usr/bin:/bin', 'LC_ALL': 'C.UTF-8'},
    )
    name, sep, version = result.stdout.strip().partition(' ')
    if result.returncode == 0 and sep and name == package and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9:.+_~-]{0,127}', version):
        return version
    return ''


def installed_preview(operation, package, mode):
    if operation != 'install' or package == YAVER_HELPER_PACKAGE:
        return None
    try:
        version = installed_native_version(package)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if not version:
        return None
    review = make_review(operation, package, mode, [])
    meta = _inspect_package_meta(None, operation, package, [])
    meta.update(installed=True, installedVersion=version, repo='local',
                requiresAuth=False, alreadyInstalledShortCircuit=True)
    return dict(review=review, digest=digest(review), backup='', fresh=False, meta=meta)


def _find_verified_alternatives(package):
    """Read-only lookup of verified alternative sources (Flatpak) ONLY when absent from official repos."""
    notes = []
    flatpak_bin = Path('/usr/bin/flatpak')
    if flatpak_bin.is_file() and re.fullmatch(r'[a-z0-9][a-z0-9@._+\-]{0,79}', package or ''):
        try:
            proc = subprocess.run(
                [str(flatpak_bin), 'search', '--columns=application,name,version', package],
                capture_output=True, text=True, timeout=3, check=False,
                env={'PATH': '/usr/bin:/bin', 'LC_ALL': 'C.UTF-8', 'HOME': str(Path.home())},
            )
            if proc.returncode == 0 and proc.stdout.strip():
                found = []
                for ln in proc.stdout.splitlines():
                    parts = [p.strip() for p in ln.split('\t')]
                    if not parts or not parts[0] or '.' not in parts[0]:
                        continue
                    app_id = parts[0]
                    app_name = parts[1] if len(parts) > 1 and parts[1] else app_id
                    app_ver = f" ({parts[2]})" if len(parts) > 2 and parts[2] else ''
                    if package.casefold() in app_id.casefold() or package.casefold() in app_name.casefold():
                        found.append(f"{app_name} [{app_id}]{app_ver}")
                    if len(found) >= 2:
                        break
                if found:
                    notes.append('Alternatif Flatpak eşleşmesi: ' + ', '.join(found) + '.')
        except (OSError, subprocess.SubprocessError):
            pass
    if Path('/usr/bin/paru').is_file() or Path('/usr/bin/yay').is_file():
        notes.append('AUR bu sürümde güvenlik nedeniyle otomatik etkinleştirilmez.')
    return ' '.join(notes)


def _parse_subvolume(source):
    match = re.search(r'\[([^\]]+)\]', str(source or ''))
    return match[1] if match else ''


def inspect_backup_readiness(
    *,
    runner=None,
    limine_default=Path('/etc/default/limine'),
    limine_sync_bin=Path('/usr/bin/limine-snapper-sync'),
    snapper_bin=Path('/usr/bin/snapper'),
):
    """Unprivileged, read-only Btrfs/Snapper/Limine preflight without requiring root /.snapshots access."""
    run = runner or subprocess.run
    info = {
        'btrfs_root': False,
        'root_subvolume': '',
        'boot_fstype': '',
        'home_separate': False,
        'home_subvolume': '',
        'snapper_installed': snapper_bin.is_file(),
        'snapper_root_ok': False,
        'snapper_home_ok': False,
        'limine_present': limine_default.is_file() or limine_sync_bin.is_file(),
        'limine_snapshots_configured': False,
        'limine_sync_active': False,
        'limine_sync_bin': limine_sync_bin.is_file(),
    }
    try:
        root_m = run(['/usr/bin/findmnt', '-n', '-o', 'FSTYPE,SOURCE', '/'], capture_output=True, text=True, timeout=5)
        if root_m.returncode == 0:
            parts = root_m.stdout.strip().split(None, 1)
            if parts:
                info['btrfs_root'] = (parts[0] == 'btrfs')
                if len(parts) > 1:
                    info['root_subvolume'] = _parse_subvolume(parts[1])
        home_m = run(['/usr/bin/findmnt', '-n', '-o', 'FSTYPE,SOURCE', '/home'], capture_output=True, text=True, timeout=5)
        if home_m.returncode == 0 and home_m.stdout.strip():
            parts = home_m.stdout.strip().split(None, 1)
            info['home_separate'] = True
            if len(parts) > 1:
                info['home_subvolume'] = _parse_subvolume(parts[1])
        boot_m = run(['/usr/bin/findmnt', '-n', '-o', 'FSTYPE,SOURCE', '/boot'], capture_output=True, text=True, timeout=5)
        if boot_m.returncode == 0 and boot_m.stdout.strip():
            info['boot_fstype'] = boot_m.stdout.strip().split()[0]
    except (OSError, subprocess.TimeoutExpired):
        pass

    if info['snapper_installed']:
        try:
            cfgs = run(['/usr/bin/snapper', 'list-configs'], capture_output=True, text=True, timeout=5)
            if cfgs.returncode == 0:
                for line in cfgs.stdout.splitlines():
                    cleaned = line.replace('│', '|')
                    if '|' not in cleaned:
                        continue
                    left, right = [p.strip() for p in cleaned.split('|', 1)]
                    if left == 'root' and right == '/':
                        info['snapper_root_ok'] = True
                    elif left == 'home' and right == '/home':
                        info['snapper_home_ok'] = True
        except (OSError, subprocess.TimeoutExpired):
            pass

    if limine_default.is_file():
        try:
            text = limine_default.read_text(encoding='utf-8', errors='replace')
            info['limine_snapshots_configured'] = 'Snapshots' in text
        except OSError:
            pass
    try:
        svc = run(['/usr/bin/systemctl', 'is-active', 'limine-snapper-sync.service'], capture_output=True, text=True, timeout=5)
        info['limine_sync_active'] = (svc.returncode == 0 and svc.stdout.strip() == 'active')
    except (OSError, subprocess.TimeoutExpired):
        pass
    return info


def backup_inventory(
    *,
    runner=None,
    limine_default=Path('/etc/default/limine'),
    limine_sync_bin=Path('/usr/bin/limine-snapper-sync'),
    snapper_bin=Path('/usr/bin/snapper'),
):
    info = inspect_backup_readiness(
        runner=runner,
        limine_default=limine_default,
        limine_sync_bin=limine_sync_bin,
        snapper_bin=snapper_bin,
    )
    if not info['btrfs_root']:
        return 'Kök dosya sistemi Btrfs olarak doğrulanamadı; otomatik Snapper snapshot oluşturulamaz.'
    if not info['snapper_root_ok']:
        return 'Snapper kök (/) yapılandırması doğrulanamadı; güncelleme öncesi otomatik snapshot başarısız olursa işlem durdurulur.'
    subvol = f" ({info['root_subvolume']})" if info['root_subvolume'] else ''
    parts = [f"Snapper kök yapılandırması Btrfs /{subvol} üzerinde hazır; güncellemeden önce otomatik pre-snapshot oluşturulup doğrulanacak."]
    if info['limine_present']:
        if info['limine_sync_active']:
            parts.append('Limine snapshot eşitleme servisi etkin; yeni snapshot’ın Limine açılış kurtarma girdisi güncelleme öncesi denetlenecek.')
        elif info['limine_sync_bin']:
            parts.append('Limine eşitleme aracı kurulu ancak servis etkin görünmüyor. Gerekli kurtarma girdisi doğrulanamazsa güncelleme durdurulur.')
        else:
            parts.append('Uyarı: Limine algılandı ancak limine-snapper-sync bulunamadı; /boot FAT32 çekirdek eşlemesi doğrulanamaz.')
    if info['boot_fstype'] == 'vfat':
        parts.append('/boot ayrı FAT32 bölümüdür; Btrfs kök snapshot’ı /boot dosyalarını doğrudan içermez (çekirdek eşlemesini limine-snapper-sync yürütür).')
    if info['home_separate']:
        home_sub = f" ({info['home_subvolume']})" if info['home_subvolume'] else ''
        parts.append(f'/home ayrı alt birimdir{home_sub}; kök snapshot ev dizini verilerini geri yüklemez.')
    return ' '.join(parts)


def refresh_preview(path):
    """pacman-contrib checkupdates changes only this private metadata database."""
    binary=Path('/usr/bin/checkupdates')
    try:
        if not binary.is_file() or binary.stat().st_uid!=0 or binary.stat().st_mode&0o022:return False
        path.mkdir(mode=0o700)
        env={'PATH':'/usr/bin:/bin','LC_ALL':'C.UTF-8','HOME':str(Path.home()),'CHECKUPDATES_DB':str(path),'TMPDIR':str(path.parent)}
        process=subprocess.Popen([str(binary),'--nocolor'],stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,env=env,start_new_session=True)
        try:return process.wait(timeout=20) in (0,2)
        except subprocess.TimeoutExpired:
            try:os.killpg(process.pid,signal.SIGKILL)
            except ProcessLookupError:pass
            process.wait(timeout=2);return False
    except (OSError,subprocess.TimeoutExpired):return False


def main():
    require_normal_user()
    for line in sys.stdin:
        adapter=None;temporary=None
        try:
            if len(line)>4096:raise PackageError('İstek çok büyük.')
            data=json.loads(line)
            if data.get('provider')=='flatpak':
                if set(data)!={'operation','package','mode','provider','scope'}:raise PackageError('Flatpak isteği geçersiz.')
                from .flatpak_worker import transact
                result=transact(data['operation'],data['package'],data['mode'],data['scope'])
                if data['operation'] == 'remove':
                    from .app_cleanup import discover_app_residuals
                    residuals = discover_app_residuals(data['package'], provider='flatpak', app_id=data['package'])
                    result.setdefault('meta', {})['residuals'] = residuals
                    result['meta']['unusedDependencies'] = []
                print(json.dumps(result,ensure_ascii=False),flush=True);continue
            if data.get('provider')=='apt':
                if set(data)!={'operation','package','mode','provider','scope'}:raise PackageError('Apt isteği geçersiz.')
                from .apt_worker import transact
                result=transact(data['operation'],data['package'],data['mode'],data['scope'])
                print(json.dumps(result,ensure_ascii=False),flush=True);continue
            allowed_keys = {'operation', 'package', 'mode'}
            if not (set(data) == allowed_keys or (set(data) == (allowed_keys | {'packages'}) and data.get('operation') == 'remove')):
                raise PackageError('Paket isteği geçersiz.')
            # Validate before opening the native adapter.
            from .package_policy import request_valid
            extra_pkgs = data.get('packages')
            request_valid(data['operation'], data['package'], data['mode'], packages=extra_pkgs)
            helper_install = data['operation'] == 'install' and data['package'] == YAVER_HELPER_PACKAGE
            if helper_install:
                check_helper_repository()
            local_preview = installed_preview(data['operation'], data['package'], data['mode']) if not extra_pkgs else None
            if local_preview:
                print(json.dumps(local_preview, ensure_ascii=False), flush=True)
                continue
            temporary=tempfile.TemporaryDirectory(prefix='yaver-package-preview-')
            private=Path(temporary.name)/'database'
            fresh=data['operation']!='remove' and not helper_install and refresh_preview(private)
            adapter=Alpm(preview_database=private if fresh else None)
            # If the user asks to install a package that is ALREADY installed,
            # report its installed version directly instead of triggering an unrelated full system upgrade plan.
            already_installed = False
            if data['operation'] == 'install' and data.get('package') and not helper_install:
                local_db = adapter.lib.alpm_get_localdb(adapter.handle)
                if adapter.lib.alpm_db_get_pkg(local_db, data['package'].encode()):
                    already_installed = True
            if already_installed:
                changes = []
                review = make_review(data['operation'], data['package'], data['mode'], changes)
                meta = _inspect_package_meta(adapter, data['operation'], data['package'], changes)
                meta['alreadyInstalledShortCircuit'] = True
                meta['requiresAuth'] = False
                meta['updateAvailable'] = bool(meta.get('targetVersion') and meta.get('installedVersion') and meta['targetVersion'] != meta['installedVersion'])
                result = {'review': review, 'digest': digest(review), 'backup': '', 'fresh': fresh, 'meta': meta}
            else:
                recurse_supported = False
                multi_supported = False
                if data['operation'] == 'remove':
                    try:
                        from zipfile import ZipFile, BadZipFile
                        helper_p = Path('/usr/lib/yaver-linux/management-helper')
                        if helper_p.is_file():
                            with ZipFile(helper_p) as zf:
                                names = set(zf.namelist())
                                recurse_supported = 'remove-recurse' in names
                                multi_supported = 'multi-remove' in names
                    except (OSError, BadZipFile):
                        recurse_supported = False
                        multi_supported = False
                effective_extra = extra_pkgs if (extra_pkgs and len(extra_pkgs) > 1 and multi_supported) else None
                changes=adapter.prepare(
                    data['operation'],
                    data['package'],
                    recursive_remove=recurse_supported,
                    extra_packages=effective_extra,
                )
                review=make_review(data['operation'],data['package'],data['mode'],changes,packages=effective_extra)
                meta=_inspect_package_meta(adapter,data['operation'],data['package'],changes)
                if data['operation'] == 'remove' and data.get('package'):
                    from .app_cleanup import compute_target_unused_deps, discover_app_residuals
                    target_list = list(effective_extra or ([data['package']]))
                    unused_deps = compute_target_unused_deps(target_list, provider='pacman')
                    residuals = discover_app_residuals(
                        data['package'],
                        provider='pacman',
                        extra_packages=target_list[1:],
                    )
                    meta['unusedDependencies'] = unused_deps
                    meta['residuals'] = residuals
                    meta['recursiveRemovalInHelper'] = recurse_supported
                    meta['multiRemovalInHelper'] = multi_supported
                    if extra_pkgs and len(extra_pkgs) > 1 and not multi_supported:
                        meta['helperUpgradeNeededForMultiRemove'] = list(extra_pkgs[1:])
                result={'review':review,'digest':digest(review),'backup':backup_inventory(),'fresh':fresh,'meta':meta}
        except (ValueError,OSError) as exc:
            result={'error':str(exc) if isinstance(exc,PackageError) else 'Paket önizlemesi okunamadı; sistem değişmedi.'}
            if isinstance(exc,PackageError) and 'güvenilir sistem depolarında bulunamadı' in str(exc):
                alt=_find_verified_alternatives(data.get('package','') if isinstance(data,dict) else '')
                extra=(' ' + alt) if alt else ' Resmî Linux paket adını veya doğrulanmış Flatpak seçeneğini kontrol edebilirsin; alternatif kaynak otomatik eklenmez.'
                result['error']+=' Kurulum başlatılmadı.'+extra
        finally:
            if adapter:adapter.close()
            if temporary:temporary.cleanup()
        print(json.dumps(result,ensure_ascii=False),flush=True)


if __name__=='__main__':main()
