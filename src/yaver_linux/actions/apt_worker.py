"""Optional PackageKit (apt) transactions over the system D-Bus. No shell, apt-get, sudo or pkexec.

Preview runs Resolve + Simulate with ONLY_TRUSTED|SIMULATE (no authorization).
Execution re-simulates immediately before applying with ONLY_TRUSTED, compares the
resulting plan against the approved review, lets PackageKit own polkit, and verifies
every changed package version via Resolve afterwards.
"""
from __future__ import annotations

import json
import os
import re
import sys
import time

from .native_alpm import PackageError, digest

PKG_NAME_RE = re.compile(r'^[a-z0-9][a-z0-9+.-]{1,99}$')

PK_BUS_NAME = 'org.freedesktop.PackageKit'
PK_OBJECT_PATH = '/org/freedesktop/PackageKit'
PK_IFACE = 'org.freedesktop.PackageKit'
PK_TX_IFACE = 'org.freedesktop.PackageKit.Transaction'

# PackageKit enum values (verified against org.freedesktop.PackageKit on this system)
PK_FILTER_NONE = 0
PK_INFO_INSTALLED = 1
PK_INFO_AVAILABLE = 2
PK_INFO_UPDATING = 11
PK_INFO_INSTALLING = 12
PK_INFO_REMOVING = 13
PK_INFO_CLEANUP = 14
PK_INFO_OBSOLETING = 15
PK_INFO_REINSTALLING = 19
PK_INFO_DOWNGRADING = 20

PK_FLAG_ONLY_TRUSTED = 2
PK_FLAG_SIMULATE = 4
PK_FLAG_SIMULATE_ONLY_TRUSTED = PK_FLAG_ONLY_TRUSTED | PK_FLAG_SIMULATE  # 6
PK_EXIT_SUCCESS = 1

_INSTALL_ALLOWED_CODES = frozenset({PK_INFO_UPDATING, PK_INFO_INSTALLING, PK_INFO_CLEANUP, PK_INFO_REINSTALLING})
_REMOVE_ALLOWED_CODES = frozenset({PK_INFO_REMOVING})

_PROTECTED_EXACT = frozenset({
    'apt', 'dpkg', 'libc6', 'libc-bin', 'systemd', 'systemd-sysv',
    'bash', 'coreutils', 'login', 'passwd', 'util-linux', 'init',
    'dbus', 'pkexec', 'packagekit', 'xwayland', 'wireplumber',
    'python3', 'python3-minimal',
    'kde-plasma-desktop', 'kde-standard', 'kde-full', 'task-desktop',
    'plasma-desktop', 'plasma-workspace',
    'sddm', 'network-manager', 'sudo', 'polkitd',
})
_PROTECTED_PREFIXES = (
    'linux-image', 'kwin', 'yaver', 'plasma-', 'policykit',
    'grub', 'shim', 'initramfs-tools', 'pipewire',
)
_TASK_DESKTOP_RE = re.compile(r'^task-[a-z0-9-]+-desktop$')

_REPO_PREFIXES = ('+auto:', '+manual:', 'auto:', 'manual:')
_NOT_READY_MSG = 'PackageKit apt desteği hazır değil; işlem çalıştırılmadı.'
_TIMEOUT_MSG = 'İşlem sonucu doğrulanamadı; PackageKit hâlâ çalışıyor olabilir.'

_PK_ERROR_MESSAGES = {
    2: 'Ağ bağlantısı yok; paket işlemi tamamlanamadı. İnternet bağlantını kontrol edip yeniden dene.',
    5: 'Güvenilmeyen veya imzasız paket kaynağı reddedildi; işlem çalıştırılmadı. Resmî depo kaynaklarını kontrol et.',
    8: 'İstenen paket depolarda bulunamadı. Paket adını kontrol edip yeniden ara.',
    10: 'Paket indirilemedi; ağ bağlantısı veya depo kaynağı yanıt vermedi. Bağlantını kontrol edip yeniden dene.',
    13: 'Paket bağımlılıkları çözülemedi; işlem durduruldu. Başka bir sürüm veya Flatpak seçeneğini kontrol et.',
    15: 'Diskte yeterli boş alan olmadığı için işlem durduruldu. Gereksiz dosyaları temizleyip yeniden dene.',
    16: 'Paket işlem hatası oluştu; otomatik tekrar yapılmadı. Sistemin yazılım güncelleyicisinde bekleyen sorun olup olmadığını kontrol et.',
    17: 'İşlem iptal edildi; otomatik tekrar yapılmadı. İstersen yeniden başlatabilirsin.',
    20: 'Koruma altındaki sistem paketi kaldırılamaz. Bu paket sistemin çalışması için gereklidir.',
    26: 'Paket veritabanı başka bir güncelleme veya kurulum tarafından kilitli; işlem başlatılmadı. Diğer işlem bitince yeniden dene.',
    30: 'Güvenilmeyen veya imzasız paket kaynağı reddedildi; işlem çalıştırılmadı. Resmî depo kaynaklarını kontrol et.',
    31: 'Güvenilmeyen veya imzasız paket kaynağı reddedildi; işlem çalıştırılmadı. Resmî depo kaynaklarını kontrol et.',
}

_HINTS_NONINTERACTIVE = ('locale=tr_TR.UTF-8', 'background=false', 'interactive=false')
_HINTS_INTERACTIVE = ('locale=tr_TR.UTF-8', 'background=false', 'interactive=true')

POLKIT_BUS_NAME = 'org.freedesktop.PolicyKit1'
POLKIT_OBJECT_PATH = '/org/freedesktop/PolicyKit1/Authority'
POLKIT_IFACE = 'org.freedesktop.PolicyKit1.Authority'
_POLKIT_ACTION_IDS = {
    'install': 'org.freedesktop.packagekit.package-install',
    'remove': 'org.freedesktop.packagekit.package-remove',
}


class _PackageKitTimeout(PackageError):
    """Raised when a running transaction exceeds the inactivity timeout."""


def _is_protected_package(name: str) -> bool:
    low = str(name or '').strip().lower()
    if not low:
        return False
    return (
        low in _PROTECTED_EXACT
        or any(low.startswith(pref) for pref in _PROTECTED_PREFIXES)
        or bool(_TASK_DESKTOP_RE.fullmatch(low))
    )


def _strip_repo_prefix(data: str) -> str:
    text = str(data or '').strip()
    changed = True
    while changed:
        changed = False
        for prefix in _REPO_PREFIXES:
            if text.startswith(prefix):
                text = text[len(prefix):]
                changed = True
                break
    return text


def _parse_package_id(pkg_id: str) -> tuple[str, str, str, str]:
    parts = str(pkg_id or '').split(';')
    if len(parts) != 4:
        raise PackageError(f'Geçersiz PackageKit paket kimliği: {pkg_id}')
    name, version, arch, data = (p.strip() for p in parts)
    if not name:
        raise PackageError(f'Boş PackageKit paket adı: {pkg_id}')
    return name, version, arch, _strip_repo_prefix(data)


def validate(operation, package, mode, scope='system'):
    if operation == 'update':
        raise PackageError('Debian/Ubuntu sistem güncellemesi bu sürümde henüz desteklenmiyor; işlem çalıştırılmadı.')
    if operation not in ('install', 'remove'):
        raise PackageError('Geçersiz apt işlemi; yalnız install veya remove desteklenir.')
    if mode not in ('Root', 'Sadece Öneri'):
        raise PackageError('Çalışma modu geçersiz.')
    if scope != 'system':
        raise PackageError('Apt işlemi yalnız sistem kapsamında çalışır.')
    if not isinstance(package, str) or not PKG_NAME_RE.fullmatch(package):
        raise PackageError('Paket adı geçersiz; komut veya seçenek kabul edilmez.')


def _format_pk_error(errors=(), raw_message: str = '') -> str:
    """Format PackageKit ErrorCode / D-Bus error into a single clear Turkish message.

    ErrorCode integer is checked first; text fallback uses narrow patterns only.
    Raw English detail is truncated to 160 chars under 'Ayrıntı:'.
    """
    code = None
    detail_text = str(raw_message or '').strip()
    for item in (errors or ()):
        if isinstance(item, tuple) and len(item) >= 2:
            if code is None:
                try:
                    code = int(item[0])
                except (TypeError, ValueError):
                    pass
            if not detail_text and item[1]:
                detail_text = str(item[1]).strip()
        elif isinstance(item, str) and not detail_text:
            detail_text = item.strip()

    msg = _PK_ERROR_MESSAGES.get(code) if code is not None else None
    if not msg:
        low = detail_text.lower()
        if any(k in low for k in (
            'refusedbypolicy',
            'notauthorized',
            'org.freedesktop.policykit',
            'org.freedesktop.packagekit.transaction.refusedbypolicy',
            'not authorized',
        )):
            msg = 'Yönetici izni (Polkit) verilmediği için işlem başlatılmadı. Devam etmek için sistemin izin penceresinde onayla.'
        elif any(k in low for k in ('unable to acquire lock', 'could not get lock', 'is locked by another process')):
            msg = 'Paket veritabanı başka bir güncelleme veya kurulum tarafından kilitli; işlem başlatılmadı. Diğer işlem bitince yeniden dene.'
        elif any(k in low for k in ('no space left on device', 'not enough free space', 'not enough space')):
            msg = 'Diskte yeterli boş alan olmadığı için işlem durduruldu. Gereksiz dosyaları temizleyip yeniden dene.'
        elif any(k in low for k in ('timed out', 'timeout', 'no reply')):
            msg = _TIMEOUT_MSG
        else:
            msg = 'PackageKit işlemi tamamlanamadı; otomatik tekrar yapılmadı. Kurulu paket durumunu kontrol edip yeniden dene.'

    if detail_text:
        short = ' '.join(detail_text.split())[:160]
        return f'{msg}\nAyrıntı: {short}'
    return msg


class PackageKitApi:
    """Thin Gio D-Bus client for org.freedesktop.PackageKit (no shell, no sudo/pkexec)."""

    def __init__(self, timeout_s: int = 300) -> None:
        try:
            import gi
            gi.require_version('Gio', '2.0')
            gi.require_version('GLib', '2.0')
            from gi.repository import Gio, GLib
        except (ImportError, ValueError):
            raise PackageError(_NOT_READY_MSG) from None
        self._Gio = Gio
        self._GLib = GLib
        self._timeout_s = int(timeout_s)
        try:
            self._bus = Gio.bus_get_sync(Gio.BusType.SYSTEM, None)
            self._pk = Gio.DBusProxy.new_sync(
                self._bus, Gio.DBusProxyFlags.NONE, None,
                PK_BUS_NAME, PK_OBJECT_PATH, PK_IFACE, None,
            )
        except Exception:
            raise PackageError(_NOT_READY_MSG) from None

    def backend(self) -> str:
        try:
            val = self._pk.get_cached_property('BackendName')
            if val is not None:
                return str(val.unpack() or '').strip().lower()
        except Exception:
            pass
        return ''

    def _run_tx(self, invoke, *, timeout_s: int | None = None, on_progress=None, hints=_HINTS_NONINTERACTIVE):
        Gio, GLib = self._Gio, self._GLib
        try:
            tx_path_var = self._pk.call_sync('CreateTransaction', None, Gio.DBusCallFlags.NONE, 10_000, None)
            tx_path = tx_path_var.unpack()[0]
            tx = Gio.DBusProxy.new_sync(
                self._bus, Gio.DBusProxyFlags.NONE, None,
                PK_BUS_NAME, tx_path, PK_TX_IFACE, None,
            )
            if hints:
                try:
                    tx.call_sync(
                        'SetHints',
                        GLib.Variant('(as)', (list(hints),)),
                        Gio.DBusCallFlags.NONE, 10_000, None,
                    )
                except Exception:
                    pass
        except Exception as exc:
            raise PackageError(_format_pk_error(raw_message=str(exc))) from None

        packages: list[tuple[int, str, str]] = []
        errors: list[tuple[int, str]] = []
        finished_info: dict[str, int] = {'code': 0}
        loop = GLib.MainLoop()
        idle_limit = int(timeout_s or self._timeout_s)
        state = {'timed_out': False, 'timer_id': 0}

        def _arm_timer():
            if state['timer_id']:
                try:
                    GLib.source_remove(state['timer_id'])
                except Exception:
                    pass
            state['timer_id'] = GLib.timeout_add_seconds(idle_limit, _on_timeout)

        def _on_timeout():
            state['timer_id'] = 0
            if not state['timed_out']:
                state['timed_out'] = True
                try:
                    tx.call_sync('Cancel', None, Gio.DBusCallFlags.NONE, 5_000, None)
                except Exception:
                    pass
                # Wait up to 20s for Finished after Cancel
                state['timer_id'] = GLib.timeout_add_seconds(20, _on_final_timeout)
                return False
            return False

        def _on_final_timeout():
            state['timer_id'] = 0
            if loop.is_running():
                loop.quit()
            return False

        def _on_signal(_proxy, _sender, signal_name, params):
            try:
                args = params.unpack()
                if signal_name == 'Package' and len(args) >= 3:
                    packages.append((int(args[0]), str(args[1]), str(args[2])))
                    if not state['timed_out']:
                        _arm_timer()
                elif signal_name == 'ItemProgress' and len(args) >= 3:
                    if not state['timed_out']:
                        _arm_timer()
                    if on_progress:
                        on_progress(str(args[0]), int(args[2]))
                elif signal_name == 'ErrorCode' and len(args) >= 2:
                    errors.append((int(args[0]), str(args[1])))
                elif signal_name == 'Finished' and len(args) >= 1:
                    finished_info['code'] = int(args[0])
                    if loop.is_running():
                        loop.quit()
            except Exception:
                pass

        sub_id = tx.connect('g-signal', _on_signal)
        _arm_timer()
        try:
            invoke(tx, Gio, GLib)
            if finished_info['code'] == 0:
                loop.run()
        except Exception as exc:
            raise PackageError(_format_pk_error(raw_message=str(exc))) from None
        finally:
            if state['timer_id']:
                try:
                    GLib.source_remove(state['timer_id'])
                except Exception:
                    pass
            try:
                tx.disconnect(sub_id)
            except Exception:
                pass

        if state['timed_out']:
            raise _PackageKitTimeout(_TIMEOUT_MSG)
        return packages, finished_info['code'], errors

    def resolve(self, names) -> list[tuple[int, str, str]]:
        name_list = [names] if isinstance(names, str) else list(dict.fromkeys(names))
        if not name_list:
            return []
        packages, exit_code, errors = self._run_tx(
            lambda tx, Gio, GLib: tx.call_sync(
                'Resolve',
                GLib.Variant('(tas)', (PK_FILTER_NONE, name_list)),
                Gio.DBusCallFlags.NONE, 30_000, None,
            ),
            timeout_s=45,
            hints=_HINTS_NONINTERACTIVE,
        )
        if exit_code != PK_EXIT_SUCCESS:
            raise PackageError(_format_pk_error(errors))
        return packages

    def _invoke_op(self, tx, Gio, GLib, operation: str, ids: list[str], flags: int):
        if operation == 'install':
            tx.call_sync(
                'InstallPackages',
                GLib.Variant('(tas)', (flags, list(ids))),
                Gio.DBusCallFlags.NONE, 30_000, None,
            )
        else:
            tx.call_sync(
                'RemovePackages',
                GLib.Variant('(tasbb)', (flags, list(ids), True, False)),
                Gio.DBusCallFlags.NONE, 30_000, None,
            )

    def simulate(self, operation: str, ids: list[str]) -> list[tuple[int, str, str]]:
        packages, exit_code, errors = self._run_tx(
            lambda tx, Gio, GLib: self._invoke_op(tx, Gio, GLib, operation, ids, PK_FLAG_SIMULATE_ONLY_TRUSTED),
            timeout_s=60,
            hints=_HINTS_NONINTERACTIVE,
        )
        if exit_code != PK_EXIT_SUCCESS:
            raise PackageError(_format_pk_error(errors))
        return packages

    def check_polkit_will_prompt(self, operation: str) -> tuple[bool, str]:
        """Non-interactive Polkit CheckAuthorization check for this process.

        Returns (True, '') ONLY when Polkit confirms the user is NOT already
        authorized AND an authentication challenge (password prompt) will occur.
        Fails closed (False, reason) when already authorized (e.g. auth_admin_keep
        cache or permissive policy rule) or when the check cannot be completed.
        """
        action_id = _POLKIT_ACTION_IDS.get(str(operation or '').strip().lower())
        if not action_id:
            return False, 'Bilinmeyen apt işlemi için Polkit denetimi yapılamadı.'
        Gio, GLib = self._Gio, self._GLib
        try:
            unique_name = str(self._bus.get_unique_name() or '').strip()
            if not unique_name:
                return False, 'Sistem D-Bus bağlantı adı alınamadı.'
            polkit = Gio.DBusProxy.new_sync(
                self._bus, Gio.DBusProxyFlags.NONE, None,
                POLKIT_BUS_NAME, POLKIT_OBJECT_PATH, POLKIT_IFACE, None,
            )
            subject = ('system-bus-name', {'name': GLib.Variant('s', unique_name)})
            params = GLib.Variant('((sa{sv})sa{ss}us)', (subject, action_id, {}, 0, ''))
            result = polkit.call_sync('CheckAuthorization', params, Gio.DBusCallFlags.NONE, 5_000, None)
            unpacked = result.unpack()
            if not unpacked or not isinstance(unpacked[0], tuple) or len(unpacked[0]) < 2:
                return False, 'Polkit denetim yanıtı geçersiz.'
            is_authorized, is_challenge = bool(unpacked[0][0]), bool(unpacked[0][1])
            if is_authorized:
                return False, 'Yetki zaten hatırlanıyor veya parolasız geçiyor; açık kart onayı gerekli.'
            if not is_challenge:
                return False, 'Polkit parola penceresi açmayacak; açık kart onayı gerekli.'
            return True, ''
        except Exception as exc:
            return False, f'Polkit yetki denetimi yapılamadı: {str(exc)[:120]}'

    def run(self, operation: str, ids: list[str], progress=None) -> tuple[int, str]:
        _, exit_code, errors = self._run_tx(
            lambda tx, Gio, GLib: self._invoke_op(tx, Gio, GLib, operation, ids, PK_FLAG_ONLY_TRUSTED),
            timeout_s=self._timeout_s,
            on_progress=progress,
            hints=_HINTS_INTERACTIVE,
        )
        return exit_code, (_format_pk_error(errors) if exit_code != PK_EXIT_SUCCESS or errors else '')


def _installed_versions(api, names: list[str]) -> dict[str, str]:
    """Resolve installed versions for all names in a single Resolve call.

    Raises PackageError on query failure — callers must never invent empty versions.
    """
    unique_names = list(dict.fromkeys(names))
    if not unique_names:
        return {}
    rows = api.resolve(unique_names)
    versions: dict[str, str] = {}
    name_set = set(unique_names)
    for info_code, pkg_id, _summary in rows:
        if info_code != PK_INFO_INSTALLED:
            continue
        p_name, p_ver, _p_arch, _p_data = _parse_package_id(pkg_id)
        if p_name in name_set and p_name not in versions:
            versions[p_name] = p_ver
    return versions


def _build_changes_from_simulation(operation: str, target_package: str, sim_rows, api) -> tuple[list[dict], list[str]]:
    changes: list[dict] = []
    seen_names: set[str] = set()
    for info_code, pkg_id, _summary in sim_rows:
        p_name, p_ver, p_arch, p_data = _parse_package_id(pkg_id)
        if operation == 'install':
            if info_code == PK_INFO_DOWNGRADING:
                raise PackageError(f'Kurulum planı sürüm düşürme içeriyor ({p_name}); güvenlik nedeniyle reddedildi.')
            if info_code in (PK_INFO_REMOVING, PK_INFO_OBSOLETING):
                raise PackageError(f'Kurulum planı mevcut paket kaldırmayı içeriyor ({p_name}); güvenlik nedeniyle reddedildi.')
            if info_code not in _INSTALL_ALLOWED_CODES:
                raise PackageError(f'Kurulum planında tanınmayan PackageKit işlem kodu ({info_code}: {p_name}); plan reddedildi.')
            if info_code == PK_INFO_CLEANUP:
                continue
            row_op = 'install'
            new_ver = p_ver
        else:
            if info_code not in _REMOVE_ALLOWED_CODES:
                raise PackageError(f'Kaldırma planında tanınmayan PackageKit işlem kodu ({info_code}: {p_name}); plan reddedildi.')
            if _is_protected_package(p_name):
                raise PackageError(f'Koruma altındaki sistem paketi ({p_name}) kaldırma planında; işlem reddedildi.')
            row_op = 'remove'
            new_ver = ''

        if p_name in seen_names:
            continue
        seen_names.add(p_name)
        changes.append({
            'name': p_name,
            'id': f'{p_name};{p_ver};{p_arch};{p_data}',
            'old': '',
            'new': new_ver,
            'source': p_data or 'apt',
            'operation': row_op,
            'download': 0,
            'installed_size': 0,
        })

    if operation == 'install' and (not changes or not any(c['name'] == target_package for c in changes)):
        raise PackageError(f'Kurulum planı hedef paketi ({target_package}) içermiyor; işlem çalıştırılmadı.')
    if operation == 'remove' and not changes:
        raise PackageError(f"'{target_package}' için geçerli kaldırma planı oluşturulamadı.")

    # Single batched Resolve call; errors propagate and reject the preview (never invent old='').
    old_map = _installed_versions(api, [c['name'] for c in changes])
    for row in changes:
        row['old'] = old_map.get(row['name'], '')

    changes.sort(key=lambda row: row['name'])
    return changes, sorted(seen_names)


def _select_target_id(operation: str, package: str, resolve_rows) -> tuple[str, str]:
    """Return (package_id, installed_version) for the requested package."""
    installed_id = ''
    installed_ver = ''
    available_id = ''
    for info_code, pkg_id, _summary in resolve_rows:
        try:
            p_name, p_ver, _p_arch, _p_data = _parse_package_id(pkg_id)
        except PackageError:
            continue
        if p_name != package:
            continue
        if info_code == PK_INFO_INSTALLED and not installed_id:
            installed_id = pkg_id
            installed_ver = p_ver
        elif info_code == PK_INFO_AVAILABLE and not available_id:
            available_id = pkg_id

    if operation == 'install':
        if installed_id and not available_id:
            return '', installed_ver
        if available_id:
            return available_id, installed_ver
        if installed_id:
            return '', installed_ver
        raise PackageError(f"'{package}' paketi resmî apt depolarında bulunamadı; işlem çalıştırılmadı.")
    # remove
    if not installed_id:
        raise PackageError(f"'{package}' paketi sistemde kurulu görünmüyor; kaldırma planı hazırlanmadı.")
    if _is_protected_package(package):
        raise PackageError(f'Koruma altındaki sistem paketi ({package}) kaldırılamaz.')
    return installed_id, installed_ver


def transact(operation, package, mode, scope='system', request=None, emit=lambda event: None, api=None):
    started = time.monotonic()
    validate(operation, package, mode, scope)
    if request is not None:
        if mode == 'Sadece Öneri':
            raise PackageError('Sadece Öneri modunda apt değişikliği çalışmaz.')
        keys = set(request)
        base_keys = {'review', 'digest', 'issued', 'nonce', 'backup_override'}
        allowed_optional = {'direct_polkit', 'user_initiated', 'exact_match'}
        if not (base_keys <= keys <= (base_keys | allowed_optional)) or request['digest'] != digest(request['review']):
            raise PackageError('Apt onay planı değişti.')
        if 'direct_polkit' in request and type(request['direct_polkit']) is not bool:
            raise PackageError('Apt onay kaydı geçersiz.')
        if 'user_initiated' in request and type(request['user_initiated']) is not bool:
            raise PackageError('Apt onay kaydı geçersiz.')
        if 'exact_match' in request and type(request['exact_match']) is not bool:
            raise PackageError('Apt onay kaydı geçersiz.')
        if type(request['issued']) not in (int, float) or not 0 <= time.time() - request['issued'] <= 120:
            raise PackageError('Apt onayı eskidi.')

    if api is None:
        api = PackageKitApi()

    backend_name = str(api.backend() or '').strip().lower()
    if backend_name != 'apt':
        raise PackageError(_NOT_READY_MSG)

    resolve_rows = api.resolve([package])
    target_id, installed_ver = _select_target_id(operation, package, resolve_rows)

    if operation == 'install' and not target_id and installed_ver:
        review = {
            'operation': operation,
            'package': package,
            'mode': mode,
            'changes': [],
            'risk': 2,
            'backup_note': 'PackageKit (apt) güvenli işlem; otomatik sistem snapshot alınmaz.',
            'provider': 'apt',
            'scope': scope,
        }
        meta = {
            'manager': 'apt (PackageKit)',
            'installed': True,
            'installedVersion': installed_ver,
            'targetVersion': installed_ver,
            'repo': 'local',
            'requiresAuth': False,
            'alreadyInstalledShortCircuit': True,
        }
        return {'review': review, 'digest': digest(review), 'meta': meta}

    sim_rows = api.simulate(operation, [target_id])
    changes, _ = _build_changes_from_simulation(operation, package, sim_rows, api)

    risk = 3 if operation == 'remove' else 2
    review = {
        'operation': operation,
        'package': package,
        'mode': mode,
        'changes': changes,
        'risk': risk,
        'backup_note': 'PackageKit (apt) güvenli işlem; otomatik sistem snapshot alınmaz.',
        'provider': 'apt',
        'scope': scope,
    }
    captured = {'review': review, 'digest': digest(review)}

    if request is None:
        meta = {
            'manager': 'apt (PackageKit)',
            'installed': bool(installed_ver),
            'installedVersion': installed_ver,
            'targetVersion': next((c['new'] for c in changes if c['name'] == package), installed_ver),
            'repo': next((c['source'] for c in changes if c['name'] == package), 'apt'),
            'requiresAuth': True,
        }
        captured['meta'] = meta
        return captured

    if review != request['review']:
        emit(dict(event='review_changed', **captured))
        return captured

    if request.get('direct_polkit') is True:
        # Fail closed: missing source/exact_match flags are treated as False, NEVER True.
        user_initiated = request.get('user_initiated', False) is True
        exact_match = request.get('exact_match', False) is True
        # Non-interactive Polkit check is ONLY required when the request source is not the user
        # or the package name was guessed. For an explicit user request with an exact name match,
        # proceed without an extra card even when the OS Polkit password is remembered.
        if not user_initiated or not exact_match:
            checker = getattr(api, 'check_polkit_will_prompt', None)
            if not callable(checker):
                auth_ok, auth_reason = False, 'Polkit yetki denetimi kullanılamıyor; açık kart onayı gerekli.'
            else:
                try:
                    auth_ok, auth_reason = checker(operation)
                except Exception as exc:
                    auth_ok, auth_reason = False, f'Polkit yetki denetimi yapılamadı: {str(exc)[:120]}'
            if not auth_ok:
                emit({
                    'event': 'auth_required',
                    'reason': str(auth_reason or 'Polkit parola penceresi doğrulanamadı.'),
                    'text': (
                        'İstek kaynağı kullanıcı değil veya paket adı tahmin edildiği için '
                        'ek kart onayı gerekiyor; işlem başlatılmadı ve sistem değiştirilmedi.'
                    ),
                })
                return captured

    emit({'event': 'committing', 'text': 'Onaylanan apt paket planı PackageKit ile uygulanıyor.'})

    def _progress(pkg_id, percent):
        emit({'event': 'progress', 'package': _parse_package_id(pkg_id)[0] if ';' in str(pkg_id) else str(pkg_id), 'percent': percent})

    run_error = ''
    timed_out = False
    exit_code = 0
    try:
        exit_code, raw_run_error = api.run(operation, [target_id], _progress)
        if raw_run_error:
            # PackageKitApi.run already formats ErrorCode errors; format only raw strings from fakes.
            run_error = (
                raw_run_error
                if ('Ayrıntı:' in raw_run_error or raw_run_error in _PK_ERROR_MESSAGES.values() or 'Polkit' in raw_run_error)
                else _format_pk_error(raw_message=raw_run_error)
            )
    except _PackageKitTimeout as exc:
        timed_out = True
        run_error = str(exc)
    except PackageError as exc:
        run_error = str(exc)
    except Exception as exc:
        run_error = _format_pk_error(raw_message=str(exc))

    completed = (exit_code == PK_EXIT_SUCCESS and not run_error and not timed_out)
    emit({'event': 'verifying', 'text': 'Kurulu paket sürümleri doğrulanıyor.'})

    verify_error = ''
    current: dict[str, str] = {}
    try:
        current = _installed_versions(api, [row['name'] for row in changes])
    except Exception as exc:
        verify_error = str(exc)

    duration = time.monotonic() - started
    if verify_error:
        success = False
        partial = False
        rows = [dict(row, observed=None) for row in changes]
        headline = 'Apt paket işleminin sonucu doğrulanamadı.'
        lines = [
            headline,
            f'Sürüm doğrulama sorgusu başarısız oldu; işlem sonucu doğrulanamadı. İşlem süresi: {duration:.1f} sn.',
        ]
        if run_error:
            lines.append(f'Neden: {run_error}')
        lines.append(f'Doğrulama hatası: {verify_error}')
        lines.append('Otomatik tekrar yapılmadı. Kurulu paket durumunu elle denetle.')
    else:
        matched = [row for row in changes if current.get(row['name'], '') == row['new']]
        altered = [row for row in changes if current.get(row['name'], '') != row['old']]
        success = bool(completed and len(matched) == len(changes))
        partial = bool(not success and altered)
        rows = [dict(row, observed=current.get(row['name'], '')) for row in changes]

        if success:
            headline = 'Apt paket işlemi tamamlandı.'
        elif timed_out:
            headline = 'Apt paket işlem sonucu doğrulanamadı; PackageKit hâlâ çalışıyor olabilir.'
        elif partial:
            headline = 'Apt paket işlemi kısmen tamamlandı.'
        else:
            headline = 'Apt paket işlemi tamamlanamadı; onaylanan hedeflerde değişiklik görülmedi.'

        lines = [
            headline,
            f'Doğrulanan değişiklik: {len(matched)}/{len(changes)}. İşlem süresi: {duration:.1f} sn.',
        ]
        if run_error and not (timed_out and run_error == _TIMEOUT_MSG):
            lines.append(f'Neden: {run_error}')
        lines.extend(
            f"• {row['name']}: {row['old'] or 'kurulu değildi'} → {current.get(row['name'], '') or 'kaldırıldı'}"
            for row in altered[:30]
        )
        if not success:
            lines.append('Otomatik tekrar yapılmadı.' if run_error else 'Kurulu sürümleri kontrol edip yeniden dene. Otomatik tekrar yapılmadı.')

    emit(dict(
        event='result',
        success=success,
        partial=partial,
        text='\n'.join(lines),
        duration=round(duration, 2),
        changes=rows,
    ))
    return captured


def main():
    if os.geteuid() == 0:
        return 1
    try:
        line = sys.stdin.readline(1_000_001)
        if len(line) > 1_000_000:
            raise PackageError('Apt isteği çok büyük.')
        request = json.loads(line)
        review = request['review']
        transact(
            review['operation'],
            review['package'],
            review['mode'],
            review.get('scope', 'system'),
            request,
            lambda event: print(json.dumps(event, ensure_ascii=False), flush=True),
        )
        return 0
    except Exception as exc:
        print(
            json.dumps(
                {
                    'event': 'result',
                    'success': False,
                    'text': str(exc) if isinstance(exc, PackageError) else 'Apt işlemi tamamlanamadı.',
                },
                ensure_ascii=False,
            ),
            flush=True,
        )
        return 1


if __name__ == '__main__':
    raise SystemExit(main())
