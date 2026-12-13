"""Read-only Linux OS, kernel, driver, and systemd service events for Sistem Olayları.

Translates common Linux/KDE/Wayland/Btrfs/Snapper/Limine/UFW/systemd events into
clear, deterministic Turkish without LLM or paid API calls. Unknown events never
receive fabricated causes or invented fixes; their sanitized raw journalctl lines
remain available under expandable Technical Details.
"""
from datetime import datetime, timezone
import json
import re
import subprocess
from pathlib import Path

from .diagnostics import sanitize_technical_log
from .time_format import format_local_date, format_local_datetime, format_local_time, parse_local


_SYSTEMD_UNIT_RE = re.compile(
    r'\b[\w.:+-]+@[\w.:+-]+\.(?:service|scope|slice|socket|target|timer|mount|device|path)\b'
)

_SEVERITY_ORDER = {'Kritik': 0, 'Uyarı': 1, 'Bilgilendirme': 2}
_SEVERITY_KEY = {'Kritik': 'critical', 'Uyarı': 'warning', 'Bilgilendirme': 'info'}

_PRIORITY_SEVERITY = {
    '0': 'Kritik',
    '1': 'Kritik',
    '2': 'Kritik',
    '3': 'Kritik',
    '4': 'Uyarı',
    '5': 'Bilgilendirme',
    '6': 'Bilgilendirme',
    '7': 'Bilgilendirme',
}

_DRIVER_HINTS = (
    ('amdgpu', 'AMD grafik sürücüsü'),
    ('nvidia', 'NVIDIA grafik sürücüsü'),
    ('nouveau', 'Nouveau grafik sürücüsü'),
    ('i915', 'Intel grafik sürücüsü'),
    ('xe ', 'Intel Xe grafik sürücüsü'),
    ('drm', 'Linux DRM grafik alt sistemi'),
    ('iwlwifi', 'Intel Wi-Fi sürücüsü'),
    ('r8169', 'Realtek Ethernet sürücüsü'),
    ('r8168', 'Realtek Ethernet sürücüsü'),
    ('mt79', 'MediaTek Wi-Fi sürücüsü'),
    ('ath1', 'Qualcomm Wi-Fi sürücüsü'),
    ('btusb', 'Bluetooth USB sürücüsü'),
    ('snd_hda', 'HD ses sürücüsü'),
    ('nvme', 'NVMe depolama sürücüsü'),
)


def sanitize_journal_text(text):
    """Sanitize raw journalctl lines (masking credentials & MAC addresses) without corrupting systemd units or technical identifiers."""
    raw = str(text or '')
    placeholders = {}

    def _hold(match):
        token = f'__SYSUNIT{len(placeholders)}__'
        placeholders[token] = match.group(0)
        return token

    protected = _SYSTEMD_UNIT_RE.sub(_hold, raw)
    cleaned = sanitize_technical_log(protected)
    for token, original in placeholders.items():
        cleaned = cleaned.replace(token, original)
    return cleaned


def _format_local_datetime_seconds(value, *, tz_name=None):
    dt = parse_local(value, tz_name=tz_name)
    if dt is None:
        return str(value or '').strip()
    return dt.strftime('%d.%m.%Y %H:%M:%S')


def _clean_source_name(ident, unit):
    src = (ident or '').strip()
    u = (unit or '').strip()
    if src and src not in ('kernel', 'systemd'):
        return sanitize_journal_text(src)[:48]
    if u:
        u_clean = sanitize_journal_text(u)
        if u_clean.endswith('.service'):
            u_clean = u_clean[:-8]
        return u_clean[:48]
    return sanitize_journal_text(src or 'sistem')[:48]


def _normalize_unknown_signature(message):
    """Create a stable grouping key for repeated unknown log lines (stripping volatile numbers/hex)."""
    low = (message or '').lower().strip()
    low = re.sub(r'0x[0-9a-f]+', '0x#', low)
    low = re.sub(r'\b\d+\b', '#', low)
    low = re.sub(r'\s+', ' ', low)
    return low[:96]


def _detect_driver(low_msg):
    for key, label in _DRIVER_HINTS:
        if key in low_msg:
            return label
    return ''


def _default_category(low_id, low_unit, low_msg):
    if any(k in low_id or k in low_unit for k in ('kwin', 'plasmashell', 'plasma-', 'sddm', 'xdg-desktop-portal')):
        return 'Masaüstü'
    if any(k in low_id or k in low_unit for k in ('pipewire', 'wireplumber', 'pulseaudio')):
        return 'Ses / Medya'
    if any(k in low_id or k in low_unit for k in ('networkmanager', 'wpa_supplicant', 'systemd-networkd', 'systemd-resolved', 'bluetooth')):
        return 'Ağ'
    if 'limine-snapper' in low_id or 'limine-snapper' in low_unit or 'snapper' in low_id:
        return 'Önyükleme / Snapshot'
    if low_id == 'kernel':
        if _detect_driver(low_msg):
            return 'Sürücü'
        return 'Çekirdek'
    if low_id == 'systemd' or low_unit.endswith(('.service', '.timer', '.socket')):
        return 'Servis'
    return 'Sistem'


_KERNEL_MEMINFO_RE = re.compile(
    r'^(?:mem-info:|node\s+\d+\s+(?:dma|dma32|normal|movable|hugepages|active_anon)|'
    r'\d+\s+pages\s+(?:ram|reserved|cma\s+reserved|hwpoisoned|highmem|in\s+swap\s+cache)|'
    r'\d+\s+total\s+pagecache\s+pages|(?:total|free)\s+swap\s*=|'
    r'lowmem_reserve\[|active_anon:|memory\s+cgroup\s+min\s+protection)',
    re.I,
)
_KERNEL_TRACE_RE = re.compile(
    r'^(?:call\s+trace:|</?task>|rip:|rsp:|rax:|rdx:|rbp:|r1[0-5]:|code:|'
    r'modules\s+linked\s+in:|cpu:\s+\d+\s+|hardware\s+name:|---\[\s*end\s+trace|'
    r'(?:\?\s+)?[a-z_][\w.]*\+0x[0-9a-f]+/0x[0-9a-f]+)',
    re.I,
)


_CHILD_UNIT_FAILURE_RE = re.compile(r'^(\S+\.(?:service|scope|socket|timer|mount|path|target)):\s')

# (all needles lower-case, title, plain Turkish description of the concrete harmless mechanism)
_BENIGN_SIGNATURES = (
    (('ignoring duplicate name',), 'dbus_duplicate_name',
     'Aynı D-Bus hizmeti için iki tanım dosyası bulundu',
     'Birden fazla paket aynı D-Bus hizmet adını tanımlıyor; sistem ilkini kullanıp diğerini yok saydı. '
     'Hizmet çalışmaya devam eder.'),
    (('is not named after the d-bus name',), 'dbus_service_file_name',
     'D-Bus hizmet dosyasının adı standart biçimde değil',
     'Bir paketin D-Bus hizmet dosyası, tanımladığı hizmet adıyla aynı adı taşımıyor. Bu bir paketleme '
     'biçim uyarısıdır; hizmet normal çalışır.'),
    (('activation request for', 'could not be found'), 'dbus_optional_service_missing',
     'Kurulu olmayan isteğe bağlı bir hizmet istendi',
     'Bir masaüstü bileşeni, bu bilgisayarda kurulu olmayan isteğe bağlı bir hizmeti (ör. Bluetooth, mobil '
     'modem veya Thunderbolt) yoklamak istedi. İlgili donanımı kullanmıyorsan sorun yoktur.'),
    (('could not activate remote peer', 'unknown unit'), 'dbus_optional_peer_missing',
     'Kurulu olmayan isteğe bağlı bir hizmete bağlanılamadı',
     'Bir masaüstü bileşeni kurulu olmayan isteğe bağlı bir hizmete bağlanmayı denedi ve bulamadı.'),
    (('failed to connect to bolt manager',), 'bolt_missing',
     'Thunderbolt yönetim hizmeti bulunmuyor',
     'Thunderbolt aygıt yönetimi hizmeti kurulu veya çalışır durumda değil. Thunderbolt aygıtı kullanmıyorsan '
     'sorun yoktur.'),
    (('bluez5', 'bluez system service is not available'), 'bluez_missing',
     'Bluetooth sistem hizmeti çalışmıyor',
     'Ses sunucusu Bluetooth hizmetini bulamadı; Bluetooth kulaklık kullanmıyorsan sorun yoktur.'),
    (('gkr-pam', 'unable to locate daemon control file'), 'keyring_login_probe',
     'Anahtarlık, oturum açılırken henüz başlamamıştı',
     'Oturum açma sırasında anahtarlık modülü çalışan anahtarlık hizmetini aradı; hizmet oturumla birlikte '
     'sonradan başlar. Parolaların etkilenmez.'),
    (('charge thresholds are not supported',), 'powerdevil_charge_threshold',
     'Pil şarj sınırı bu donanımda desteklenmiyor',
     'Güç yönetimi pil şarj sınırını okumak istedi; bu bilgisayar veya çekirdek bu özelliği sunmuyor.'),
    (('backlighthelper',), 'powerdevil_backlight',
     'Ekran parlaklığı çekirdek arayüzü bulunmadı',
     'Güç yönetimi çekirdek üzerinden parlaklık denetimi aradı; harici monitörlü masaüstü bilgisayarlarda bu '
     'arayüz bulunmaz.'),
    (('no kernel backlight interface found',), 'powerdevil_backlight_iface',
     'Ekran parlaklığı çekirdek arayüzü bulunmadı',
     'Harici monitörlü masaüstü bilgisayarlarda çekirdek parlaklık arayüzü bulunmaz; bu normaldir.'),
    (('ddca_',), 'powerdevil_ddc_trace',
     'Monitör DDC/CI tarama ayrıntısı kaydedildi',
     'Güç yönetimi monitörle DDC/CI üzerinden iletişim kurulabilir mi diye taradı ve ayrıntılı tanılama satırı yazdı.'),
    (('watching for dpms state changes unimplemented',), 'powerdevil_dpms',
     'Ekran güç durumu izleme bu ortamda kullanılmıyor',
     'Güç yönetimi bileşeni ekran güç durumu izlemenin bu ortamda desteklenmediğini bildirdi.'),
    (('handle button events action could not check for screen configuration',), 'powerdevil_buttons',
     'Güç düğmesi eylemi ekran düzenini başlangıçta okuyamadı',
     'Güç yönetimi açılış sırasında ekran düzeni hazır olmadan okumayı denedi.'),
    (('there appears to be another mdns responder running',), 'mdns_other_responder',
     'Yerel ağ ad çözümlemesini (mDNS) başka bir hizmet de yapıyor',
     'systemd-resolved, aynı işi yapan başka bir hizmetin (ör. Avahi) çalıştığını gördü. İnternet bağlantısı ve '
     'normal DNS bundan etkilenmez.'),
    (('failed to find service for unity launcher',), 'plasma_unity_launcher',
     'Görev çubuğu bir uygulama rozetini eşleştiremedi',
     'Bir uygulama görev çubuğu rozeti için başlatıcı adı bildirdi ancak eşleşen başlatıcı bulunmadı.'),
    (('overrides a member of the base object',), 'qml_member_override',
     'Masaüstü arayüz kodunda geliştirici uyarısı',
     'Plasma bileşeninin arayüz kodu bir geliştirici uyarısı üretti; görünür bir etkisi yoktur.'),
    (('failed to load realtimekit property',), 'portal_rtkit_missing',
     'Gerçek zamanlı öncelik hizmeti (RealtimeKit) kurulu değil',
     'Masaüstü portalı isteğe bağlı RealtimeKit hizmetini bulamadı; uygulamalar normal öncelikle çalışır.'),
    (('as a last-resort fallback',), 'portal_fallback_backend',
     'Masaüstü portalı yedek arka ucu seçti',
     'Masaüstü portalı bir özellik için KDE arka ucu bulamayınca yedek arka ucu kullandı.'),
    (('no uuid available providing old nguid',), 'nvme_nguid',
     'NVMe disk kimliği eski biçimde bildirildi',
     'Disk, benzersiz kimliğini eski NGUID biçiminde verdi. Bu, sürücünün bilgi notudur; disk sağlığıyla ilgisi '
     'yoktur.'),
    (('had owner', 'but we thought it was'), 'qdbus_owner_race',
     'D-Bus hizmet sahibi değişimi geç fark edildi',
     'Bir hizmet yeniden başlarken uygulama eski bağlantı kimliğini kısa bir süre daha tuttu; kendiliğinden düzelir.'),
)


def _is_greeter_session(low_unit, low_id):
    """Login greeter / display manager session (system uid < 1000 user manager or the greeter itself)."""
    m = re.match(r'user@(\d+)\.service', low_unit or '')
    if m and int(m.group(1)) < 1000:
        return True
    return any(k in (low_unit or '') or k in (low_id or '') for k in ('plasmalogin', 'sddm', 'greeter', 'gdm'))


def _friendly_unit_name(unit):
    name = re.sub(r'^dbus-:[\d.]+-', '', str(unit or ''))
    name = re.sub(r'@[^.]*\.(service|scope|socket|timer|mount|path|target)$', '', name)
    name = re.sub(r'\.(service|scope|socket|timer|mount|path|target)$', '', name)
    return sanitize_journal_text(name)[:48] or str(unit or '')[:48]


def _classify_os_event(ident, unit, message, priority):
    """Classify a single journalctl entry into deterministic Turkish metadata.

    Returns dict or None (if intentionally suppressed as routine noise), with keys:
      group_key, title, description, severity, category, action, needs_action, known
    """
    low_id = (ident or '').lower().strip()
    low_unit = (unit or '').lower().strip()
    low_msg = (message or '').lower().strip()
    prio_sev = _PRIORITY_SEVERITY.get(str(priority), 'Bilgilendirme')
    source = _clean_source_name(ident, unit)

    # 1. Routine firewall packet drops (UFW / nftables / iptables) — NEVER alarm as attack or system fault
    if '[ufw block]' in low_msg or '[ufw audit]' in low_msg or ('nftables' in low_msg and 'drop' in low_msg):
        return {
            'group_key': 'fw:routine_block',
            'title': 'Güvenlik duvarı rutin gelen ağ paketlerini engelledi',
            'description': (
                'Güvenlik duvarı, izin verilmeyen rutin yerel ağ veya gelen bağlantı paketlerini '
                'beklendiği gibi engelledi. Bu durum tek başına bir saldırı veya sistem arızası anlamına gelmez.'
            ),
            'severity': 'Bilgilendirme',
            'category': 'Güvenlik Duvarı',
            'action': 'İşlem gerekmez.',
            'needs_action': False,
            'known': True,
        }

    # 2. Limine & Snapper boot/snapshot integration
    if 'limine-snapper' in low_id or 'limine-snapper' in low_unit or 'limine-snapper' in low_msg:
        if 'updated:' in low_msg and 'limine.conf' in low_msg:
            return {
                'group_key': 'limine:updated',
                'title': 'Limine önyükleme menüsü güncellendi',
                'description': 'Limine önyükleme yapılandırması güncel Btrfs snapshot listesiyle eşitlendi.',
                'severity': 'Bilgilendirme',
                'category': 'Önyükleme / Snapshot',
                'action': 'İşlem gerekmez.',
                'needs_action': False,
                'known': True,
            }
        if 'create,isdir ->' in low_msg:
            m = re.search(r'->\s*(\d+)', message)
            snap_no = f' (#{m[1]})' if m else ''
            return {
                'group_key': f'limine:snapshot:{m[1]}' if m else 'limine:snapshot',
                'title': f'Yeni Btrfs kök snapshot oluşturuldu{snap_no}',
                'description': 'Kök dosya sistemi için yeni sistem anlık görüntüsü (snapshot) kaydedildi.',
                'severity': 'Bilgilendirme',
                'category': 'Önyükleme / Snapshot',
                'action': 'İşlem gerekmez.',
                'needs_action': False,
                'known': True,
            }
        if low_msg.startswith('started ') or 'automatically synchronizes boot entries' in low_msg:
            return {
                'group_key': 'limine:started',
                'title': 'Limine snapshot eşitleme servisi başlatıldı',
                'description': 'Snapshot kayıtlarını önyükleme menüsüyle eşitleyen servis normal şekilde başlatıldı.',
                'severity': 'Bilgilendirme',
                'category': 'Önyükleme / Snapshot',
                'action': 'İşlem gerekmez.',
                'needs_action': False,
                'known': True,
            }
        if 'error' in low_msg or 'fail' in low_msg:
            return {
                'group_key': 'limine:error',
                'title': 'Limine snapshot eşitlemesi başarısız oldu',
                'description': 'Önyükleme menüsü güncel snapshot kayıtlarıyla eşitlenirken hata oluştu.',
                'severity': 'Kritik',
                'category': 'Önyükleme / Snapshot',
                'action': 'Sistem güncellemesi öncesi önyükleme ve snapshot durumunu Yaver ile incelemen önerilir.',
                'needs_action': True,
                'known': True,
            }
        return None

    # 3. Common KDE Plasma / KWin Wayland / PipeWire desktop events
    if 'does not support setting window masks' in low_msg:
        return {
            'group_key': 'kwin:window_masks',
            'title': 'Pencere maskesi özelliği Wayland üzerinde desteklenmiyor',
            'description': 'Bir uygulama özel pencere maskesi istedi ancak Wayland pencere yöneticisi (KWin) bunu desteklemediği için güvenle yok saydı.',
            'severity': 'Bilgilendirme',
            'category': 'Masaüstü',
            'action': 'İşlem gerekmez.',
            'needs_action': False,
            'known': True,
        }
    if 'failed to allocate a graphics buffer for a swapchain' in low_msg:
        return {
            'group_key': 'kwin:swapchain_buffer',
            'title': 'Grafik görüntü tamponu geçici olarak oluşturulamadı',
            'description': 'KDE Wayland pencere yöneticisi (KWin) bir pencere için grafik tamponu ayırırken geçici bir sorunla karşılaştı.',
            'severity': 'Uyarı',
            'category': 'Masaüstü',
            'action': 'Ekranda takılma veya kararma görmüyorsan işlem gerekmez; sıklaşırsa Yaver ile inceleyebilirsin.',
            'needs_action': False,
            'known': True,
        }
    if 'input method is trying to show itself but without a context' in low_msg:
        return {
            'group_key': 'kwin:input_method_no_context',
            'title': 'Giriş yöntemi etkin metin alanı olmadan tetiklendi',
            'description': 'Sanal klavye veya giriş yöntemi etkin bir metin kutusu yokken açılmaya çalıştı ve KWin tarafından iptal edildi.',
            'severity': 'Bilgilendirme',
            'category': 'Masaüstü',
            'action': 'İşlem gerekmez.',
            'needs_action': False,
            'known': True,
        }
    if 'failed to register with host portal' in low_msg or 'could not register app id' in low_msg:
        return {
            'group_key': 'desktop:host_portal_register',
            'title': 'Uygulama masaüstü portalına kaydedilemedi',
            'description': 'Bir uygulama XDG masaüstü portalına kimlik kaydı yaparken geçici erişim kısıtıyla karşılaştı.',
            'severity': 'Bilgilendirme',
            'category': 'Masaüstü',
            'action': 'İlgili uygulama normal çalışıyorsa işlem gerekmez.',
            'needs_action': False,
            'known': True,
        }
    if 'pipewire remote error' in low_msg or ('pipewire' in low_id and ('error' in low_msg or 'broken pipe' in low_msg)):
        return {
            'group_key': 'desktop:pipewire_remote_error',
            'title': 'PipeWire ses veya medya kaynağında geçici bağlantı hatası',
            'description': 'Masaüstü bileşeni kapanan veya değişen bir PipeWire ses/medya kaynağına erişirken geçici hata aldı.',
            'severity': 'Uyarı',
            'category': 'Ses / Medya',
            'action': 'Ses çıkışı, mikrofon ve ekran paylaşımı normal çalışıyorsa işlem gerekmez.',
            'needs_action': False,
            'known': True,
        }
    if 'dumped core' in low_msg or 'systemd-coredump' in low_id or 'segfault at' in low_msg:
        return {
            'group_key': f'system:crash:{source}',
            'title': f'Bir uygulama veya bileşen beklenmedik şekilde sonlandı ({source})',
            'description': 'Sistem, çalışan bir sürecin çökme kaydını oluşturdu.',
            'severity': 'Kritik',
            'category': _default_category(low_id, low_unit, low_msg),
            'action': 'Sorun tekrarlıyorsa teknik ayrıntıları açabilir veya Yaver ile inceleyebilirsin.',
            'needs_action': True,
            'known': True,
        }

    # 3a. Login-phase, optional-service and capability probes that are normal on a working desktop. Each entry
    # names the concrete harmless mechanism; anything not matched here falls through to the stricter rules below.
    for needles, key, title, description in _BENIGN_SIGNATURES:
        if all(n in low_msg for n in needles):
            return {
                'group_key': f'benign:{key}',
                'title': title,
                'description': description,
                'severity': 'Bilgilendirme',
                'category': _default_category(low_id, low_unit, low_msg),
                'action': 'İşlem gerekmez.',
                'needs_action': False,
                'known': True,
            }
    if 'atomic commit failed' in low_msg and ('eacces' in low_msg) and _is_greeter_session(low_unit, low_id):
        return {
            'group_key': 'display:greeter_drm_handover',
            'title': 'Giriş ekranı ekran denetimini masaüstü oturumuna devretti',
            'description': (
                'Giriş ekranı, oturum açıldığında ekran kartının denetimini masaüstüne bıraktı. Bu sırada eski '
                'giriş ekranının ekran güncelleme denemeleri yetki hatası (EACCES) ile reddedilir; bu beklenen bir '
                'devir adımıdır, ekran kartı veya sürücü arızası değildir.'
            ),
            'severity': 'Bilgilendirme',
            'category': 'Masaüstü',
            'action': 'İşlem gerekmez.',
            'needs_action': False,
            'known': True,
        }
    child = _CHILD_UNIT_FAILURE_RE.match(message.strip())
    if child and ('failed with result' in low_msg or 'failed to start' in low_msg):
        child_unit = child.group(1)
        manager_scope = low_unit.startswith('user@')
        friendly = _friendly_unit_name(child_unit)
        return {
            'group_key': f'systemd:failed:{child_unit}',
            'title': (f'Oturumdaki bir alt servis hata ile kapandı ({friendly})' if manager_scope
                      else f'Sistem servisi hata ile kapandı ({friendly})'),
            'description': (
                f'{friendly} servisi hata koduyla sonlandı. Bu kayıt servisi yöneten üst bileşenin '
                '(kullanıcı oturumu veya systemd) çöktüğü anlamına gelmez.'
            ),
            'severity': 'Uyarı' if manager_scope or prio_sev != 'Kritik' else 'Kritik',
            'category': 'Servis',
            'action': 'Yaver bu servisin şu anda hâlâ başarısız olup olmadığını ayrıca denetler.',
            'needs_action': not manager_scope,
            'known': True,
            'unit': child_unit,
        }

    # 3b. Common benign KDE/Qt/D-Bus desktop warnings
    if any(k in low_msg for k in (
        'connecting to deprecated signal qdbusconnectioninterface',
        'could not find slot krunner1adaptor',
        "couldn't handle call to teardown",
    )):
        return {
            'group_key': 'desktop:kde_dbus_compat',
            'title': 'KDE masaüstü iç D-Bus uyumluluk bildirimi',
            'description': 'KDE Plasma bileşenleri arasında zararsız bir eski sinyal veya iç D-Bus arayüz uyarısı kaydedildi.',
            'severity': 'Bilgilendirme',
            'category': 'Masaüstü',
            'action': 'İşlem gerekmez.',
            'needs_action': False,
            'known': True,
        }
    if 'contains supported protocols but doesn' in low_msg:
        return {
            'group_key': 'desktop:desktop_file_format',
            'title': 'Bir uygulamanın masaüstü başlatıcı dosyasında küçük biçim uyarısı var',
            'description': 'Kurulu bir uygulamanın .desktop dosyası protokol tanımı içeriyor ancak ilgili parametre alanı eksik.',
            'severity': 'Bilgilendirme',
            'category': 'Masaüstü',
            'action': 'Uygulama normal açılıyorsa işlem gerekmez.',
            'needs_action': False,
            'known': True,
        }
    if 'org.kde.runners.baloo' in low_msg or ('baloo' in low_msg and 'error requesting matches' in low_msg):
        return {
            'group_key': 'desktop:kde_baloo_runner',
            'title': 'KDE dosya arama (Baloo) geçici yanıt uyarısı',
            'description': 'Masaüstü arama bileşeni Baloo servisinden sonuç alırken geçici bir erişim uyarısı kaydetti.',
            'severity': 'Bilgilendirme',
            'category': 'Masaüstü',
            'action': 'Masaüstü araması normal çalışıyorsa işlem gerekmez.',
            'needs_action': False,
            'known': True,
        }
    if 'steam is not running' in low_msg and ('steam-runtime-steam-remote' in low_id or 'steam' in low_id or 'steam' in low_unit):
        return {
            'group_key': 'desktop:steam_not_running',
            'title': 'Steam istemcisi çalışmıyorken durum/uzaktan kontrol yoklaması yapıldı',
            'description': 'Steam başlatıcı veya uzak komut yardımcısı çalışan bir Steam oturumu aradı ancak Steam o anda açık değildi. Tek başına sistem hatası değildir.',
            'severity': 'Bilgilendirme',
            'category': 'Masaüstü',
            'action': 'Steam normal açılıp çalışıyorsa işlem gerekmez; Steam açılmıyorsa oturum günlüğünü kontrol edebilirsin.',
            'needs_action': False,
            'known': True,
        }
    if 'main process exited, code=killed' in low_msg:
        return {
            'group_key': 'systemd:process_killed',
            'title': 'Bir uygulama veya kullanıcı servisi dışarıdan sonlandırıldı',
            'description': 'Çalışan bir kullanıcı uygulaması veya servis süreci sonlandırma sinyaliyle (killed) kapandı.',
            'severity': 'Uyarı',
            'category': 'Servis',
            'action': 'Uygulama isteğin dışında kapandıysa teknik ayrıntıları inceleyebilirsin.',
            'needs_action': False,
            'known': True,
        }

    # 4. Critical storage / memory / kernel / GPU driver events
    if low_id == 'kernel' and _KERNEL_MEMINFO_RE.search(message.strip()):
        return {
            'group_key': 'kernel:mem_info_dump',
            'title': 'Çekirdek bellek durumu dökümü kaydedildi',
            'description': 'Linux çekirdeği yüksek bellek baskısı sırasında RAM ve takas alanı durum dökümü oluşturdu.',
            'severity': 'Uyarı',
            'category': 'Bellek',
            'action': 'Sistemde takılma veya ani kapanma yaşadıysan yoğun bellek kullanan uygulamaları kontrol edebilirsin.',
            'needs_action': False,
            'known': True,
        }
    if low_id == 'kernel' and _KERNEL_TRACE_RE.search(message.strip()):
        return {
            'group_key': 'kernel:trace_dump',
            'title': 'Çekirdek hata izleme dökümü kaydedildi',
            'description': 'Linux çekirdeği bir hata veya bellek baskısı anında işlemci ve çağrı yığını (stack trace) dökümü oluşturdu.',
            'severity': 'Kritik',
            'category': 'Çekirdek',
            'action': 'Tekrarlanıyorsa teknik ayrıntıları açabilir veya Yaver ile salt okunur analiz isteyebilirsin.',
            'needs_action': True,
            'known': True,
        }
    if any(k in low_msg for k in ('out of memory', 'oom-killer', 'killed process')):
        return {
            'group_key': 'kernel:oom',
            'title': 'Yetersiz bellek nedeniyle bir işlem sonlandırıldı',
            'description': 'Sistem belleği (RAM) dolduğu için Linux çekirdeği bir süreci kapattı.',
            'severity': 'Kritik',
            'category': 'Bellek',
            'action': 'Yüksek bellek kullanan uygulamaları gözden geçirmen önerilir.',
            'needs_action': True,
            'known': True,
        }
    if any(k in low_msg for k in ('btrfs error', 'ext4-fs error', 'i/o error', 'blk_update_request', 'nvme', 'read-only file system')) and any(
        e in low_msg for e in ('error', 'fail', 'corrupt', 'timeout', 'reset', 'read-only')
    ):
        return {
            'group_key': 'kernel:storage_error',
            'title': 'Disk veya dosya sistemi hatası kaydedildi',
            'description': 'Çekirdek, depolama aygıtı veya dosya sistemi erişiminde kritik bir hata bildirdi.',
            'severity': 'Kritik',
            'category': 'Disk / Depolama',
            'action': 'Önemli dosyalarının yedeğini kontrol etmen ve olayı Yaver ile incelemen önerilir.',
            'needs_action': True,
            'known': True,
        }
    if any(k in low_msg for k in ('temperature above threshold', 'thermal throttling', 'critical temperature')):
        return {
            'group_key': 'kernel:thermal',
            'title': 'Donanım yüksek sıcaklık uyarısı verdi',
            'description': 'İşlemci veya donanım bileşeni yüksek sıcaklık eşiğine yaklaştığı için koruma uyguladı.',
            'severity': 'Uyarı',
            'category': 'Donanım',
            'action': 'Donanım Bilgileri sayfasından sıcaklıkları ve soğutma akışını kontrol etmen önerilir.',
            'needs_action': True,
            'known': True,
        }

    # 4b. AMDGPU / DRM / KWin modeset & output-configuration errors: NEVER classify as harmless without evidence
    if (
        any(src in low_id or src in low_msg for src in ('amdgpu', 'kwin_wayland', 'kwin', 'drm'))
        and any(k in low_msg for k in (
            'modeset failed',
            'applying output configuration failed',
            'unsupported screen format',
            'atomic commit failed',
            'pageflip',
        ))
    ):
        return {
            'group_key': 'display:gpu_modeset_error',
            'title': 'GPU/DRM veya KWin ekran modu (modeset) hatası kaydedildi',
            'description': 'AMDGPU/DRM sürücüsü veya KWin Wayland pencere yöneticisi modeset ya da ekran çıkış yapılandırması hatası bildirdi. Yeterli doğrulama kanıtı olmadan zararsız kabul edilmemelidir.',
            'severity': 'Kritik' if prio_sev == 'Kritik' else 'Uyarı',
            'category': 'Sürücü',
            'action': 'Aktif ekran çözünürlüğü, yenileme hızı, renk/HDR biçimi ve hatanın tekrar sıklığını incele.',
            'needs_action': True,
            'known': True,
        }

    drv_label = _detect_driver(low_msg) if low_id == 'kernel' else ''
    if drv_label:
        if any(k in low_msg for k in ('gpu reset', 'ring', 'timeout', 'hang', 'page fault', 'fatal')):
            return {
                'group_key': f'driver:critical:{drv_label}',
                'title': f'{drv_label} sıfırlama veya zaman aşımı bildirdi',
                'description': f'{drv_label} çalışırken kritik bir donanım yanıt veya sıfırlama hatası kaydetti.',
                'severity': 'Kritik',
                'category': 'Sürücü',
                'action': 'Ekran donması veya görüntü bozulması yaşadıysan olayı Yaver ile incelemen önerilir.',
                'needs_action': True,
                'known': True,
            }
        if '*error*' in low_msg or 'error' in low_msg or prio_sev == 'Kritik':
            return {
                'group_key': f'driver:error:{drv_label}',
                'title': f'{drv_label} hata bildirdi',
                'description': f'Çekirdek içindeki {drv_label} bir donanım veya görüntü akışı hatası kaydetti.',
                'severity': 'Uyarı' if prio_sev != 'Kritik' else 'Kritik',
                'category': 'Sürücü',
                'action': 'Görüntü, ses veya bağlantı sorunu yaşıyorsan olayı Yaver ile inceleyebilirsin.',
                'needs_action': prio_sev == 'Kritik',
                'known': True,
            }
        return {
            'group_key': f'driver:warn:{drv_label}',
            'title': f'{drv_label} uyarı bildirdi',
            'description': f'Çekirdek içindeki {drv_label} bir uyarı kaydı oluşturdu.',
            'severity': 'Uyarı',
            'category': 'Sürücü',
            'action': 'İlgili donanım normal çalışıyorsa işlem gerekmez.',
            'needs_action': False,
            'known': True,
        }

    # 5. Common ACPI / USB / Bluetooth / Network / systemd messages
    if low_id == 'kernel' and ('acpi' in low_msg and any(k in low_msg for k in ('bios error', 'ae_not_found', 'ae_already_exists', 'warning'))):
        return {
            'group_key': 'kernel:acpi_info',
            'title': 'Anakart ACPI/BIOS tablosunda uyumluluk uyarısı',
            'description': 'Linux çekirdeği, anakart ACPI tablosunda sık görülen bir uyumluluk uyarısı kaydetti.',
            'severity': 'Bilgilendirme',
            'category': 'Çekirdek',
            'action': 'Sistem normal çalışıyorsa genellikle işlem gerekmez.',
            'needs_action': False,
            'known': True,
        }
    if low_id == 'kernel' and 'usb ' in low_msg and any(k in low_msg for k in ('device descriptor', 'cannot enable', 'reset', 'over-current')):
        sev = 'Kritik' if 'over-current' in low_msg else 'Uyarı'
        return {
            'group_key': f'kernel:usb:{sev}',
            'title': 'USB bağlantı noktası veya aygıtı uyarı verdi',
            'description': 'Bir USB aygıtı tanınırken veya iletişim kurarken sorun oluştu.',
            'severity': sev,
            'category': 'Donanım',
            'action': 'Bağlı USB aygıtında sorun varsa bağlantıyı çıkarıp farklı bir porta takabilirsin.',
            'needs_action': sev == 'Kritik',
            'known': True,
        }
    if 'bluetooth' in low_id or 'bluetooth' in low_unit or 'btusb' in low_msg:
        return {
            'group_key': f'net:bluetooth:{prio_sev}',
            'title': 'Bluetooth alt sistemi uyarı bildirdi',
            'description': 'Bluetooth servisi veya sürücüsü bağlantı ya da aygıt iletişiminde geçici bir kayıt oluşturdu.',
            'severity': prio_sev,
            'category': 'Ağ',
            'action': 'Bluetooth aygıtın normal çalışıyorsa işlem gerekmez.',
            'needs_action': prio_sev == 'Kritik',
            'known': True,
        }
    if any(k in low_id or k in low_unit for k in ('networkmanager', 'wpa_supplicant', 'systemd-resolved', 'systemd-networkd')):
        return {
            'group_key': f'net:manager:{prio_sev}',
            'title': 'Ağ servisi bağlantı uyarısı kaydetti',
            'description': 'Ağ yönetimi veya DNS çözümleme servisi geçici bir bağlantı veya yapılandırma uyarısı bildirdi.',
            'severity': prio_sev,
            'category': 'Ağ',
            'action': 'İnternet bağlantın normal çalışıyorsa işlem gerekmez; kesinti varsa Yaver ile inceleyebilirsin.',
            'needs_action': prio_sev == 'Kritik',
            'known': True,
        }
    if (low_id == 'systemd' or low_unit.endswith('.service')) and any(k in low_msg for k in ('failed with result', 'entered failed state', 'failed to start')):
        return {
            'group_key': f'systemd:failed:{source}',
            'title': f'Sistem servisi başarısız oldu ({source})',
            'description': f'{source} servisi başlatılırken veya çalışırken hata vererek durdu.',
            'severity': 'Kritik',
            'category': 'Servis',
            'action': 'Teknik ayrıntıları inceleyebilir veya Yaver ile salt okunur analiz isteyebilirsin.',
            'needs_action': True,
            'known': True,
        }
    if low_msg.startswith(('started ', 'finished ', 'reloaded ', 'reached target ')) and prio_sev == 'Bilgilendirme':
        return {
            'group_key': f'systemd:lifecycle:{source}',
            'title': f'Sistem servisi normal adımını tamamladı ({source})',
            'description': f'{source} servisi normal başlatma veya yenileme adımını tamamladı.',
            'severity': 'Bilgilendirme',
            'category': 'Servis',
            'action': 'İşlem gerekmez.',
            'needs_action': False,
            'known': True,
        }

    # 6. Unknown / unmatched event — NEVER leak raw English to default view and NEVER invent cause or fix!
    category = _default_category(low_id, low_unit, low_msg)
    sig = _normalize_unknown_signature(message)
    cat_lower = category.lower()
    # A journal priority is the program's own label, not a verified diagnosis: an unrecognised "err" line is shown
    # as an unverified warning, never as a critical system fault.
    if prio_sev == 'Kritik':
        title = f'Doğrulanmamış {cat_lower} hata kaydı ({source})'
        severity = 'Uyarı'
    elif prio_sev == 'Uyarı':
        title = f'Doğrulanmamış {cat_lower} uyarısı ({source})'
        severity = 'Uyarı'
    else:
        title = f'Doğrulanmamış {cat_lower} bildirimi ({source})'
        severity = 'Bilgilendirme'
    return {
        'group_key': f'unknown:{category}:{prio_sev}:{source}:{sig}',
        'title': title,
        'description': (
            f'{source} bu kaydı ' + ('hata' if prio_sev == 'Kritik' else 'uyarı' if prio_sev == 'Uyarı' else 'bilgi')
            + ' olarak yazdı. Yaver bu kayıt için doğrulanmış bir açıklama bilmiyor; neden ve etki kesin değil. '
            'Ham kaydı Teknik ayrıntılar bölümünde görebilir, Yaver ile incele düğmesiyle bağlamıyla birlikte '
            'analiz ettirebilirsin.'
        ),
        'severity': severity,
        'category': category,
        'action': 'Bilgisayarında bununla ilgili bir sorun görmüyorsan işlem gerekmez.',
        'needs_action': False,
        'known': False,
    }


_JOURNAL_MAIN_LIMIT = 160
_JOURNAL_LIMINE_LIMIT = 15
_UI_RAW_PREVIEW_LIMIT = 12


def _run_readonly_meta(argv, timeout=3.0):
    if not Path(argv[0]).is_file():
        return '', '', False
    env = {'PATH': '/usr/bin:/bin', 'LC_ALL': 'C.UTF-8', 'SYSTEMD_PAGER': '', 'PAGER': 'cat'}
    if '--user' in argv:
        import os
        # `systemctl --user` reaches the per-user manager over its private socket under XDG_RUNTIME_DIR.
        for name in ('XDG_RUNTIME_DIR', 'DBUS_SESSION_BUS_ADDRESS'):
            if os.environ.get(name):
                env[name] = os.environ[name]
        env.setdefault('XDG_RUNTIME_DIR', f'/run/user/{os.getuid()}')
    try:
        proc = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            timeout=timeout,
            stdin=subprocess.DEVNULL,
            env=env,
        )
        return (proc.stdout if proc.returncode == 0 else ''), (proc.stderr or ''), (proc.returncode == 0)
    except (OSError, subprocess.SubprocessError):
        return '', '', False


def _run_readonly(argv, timeout=3.0):
    out, _, _ = _run_readonly_meta(argv, timeout=timeout)
    return out


def _boot_wall_ts():
    try:
        uptime = float(Path('/proc/uptime').read_text().split()[0])
    except (OSError, ValueError, IndexError):
        return None
    return datetime.now(timezone.utc).timestamp() - uptime


# Events only seen in the first minutes after boot (login, service start-up order) and never again.
_BOOT_PHASE_S = 180.0
# An event not seen for this long is shown as past, not as a current problem.
_PAST_AFTER_S = 6 * 3600.0
_HARDWARE_CRITICAL_PREFIXES = ('kernel:storage_error', 'kernel:oom', 'kernel:thermal', 'driver:critical:',
                               'kernel:trace_dump', 'system:crash:')

_STATE_LABELS = {
    'active': 'Etkin',
    'resolved': 'Çözüldü',
    'boot': 'Açılışta geçici',
    'past': 'Geçmişte kaldı',
}


def _apply_event_state(row, *, currently_failed, boot_ts, now_ts):
    """Decide whether a grouped event describes a current problem, using independent live evidence."""
    key = row.get('groupKey', '')
    unit = row.get('unit', '')
    state = 'active'
    note = ''
    if key.startswith(('systemd:failed:', 'systemctl:failed:')) and unit and currently_failed is None:
        note = 'Servisin güncel durumu okunamadı; kaydın hâlâ geçerli olup olmadığı doğrulanamadı.'
    elif key.startswith(('systemd:failed:', 'systemctl:failed:')) and unit:
        if unit in currently_failed:
            state = 'active'
            note = f'{_friendly_unit_name(unit)} şu anda da başarısız durumda.'
        else:
            state = 'resolved'
            note = f'{_friendly_unit_name(unit)} şu anda hata durumunda değil; servis sonradan düzeldi veya normal şekilde kapandı.'
    elif boot_ts and row.get('lastTs') and float(row['lastTs']) - boot_ts <= _BOOT_PHASE_S \
            and now_ts - boot_ts > 2 * _BOOT_PHASE_S and not key.startswith(_HARDWARE_CRITICAL_PREFIXES):
        state = 'boot'
        note = 'Yalnızca açılışın ilk dakikalarında görüldü ve sonra tekrarlanmadı.'
    elif row.get('lastTs') and now_ts - float(row['lastTs']) > _PAST_AFTER_S:
        state = 'past'
        note = 'Son birkaç saattir tekrarlanmadı.'
    row['state'] = state
    row['stateLabel'] = _STATE_LABELS[state]
    row['stateNote'] = note
    if state == 'resolved' and row.get('severity') == 'Kritik':
        row['severity'] = 'Uyarı'
    if state == 'resolved':
        row['needsAction'] = False
        row['action'] = 'İşlem gerekmez; sorun tekrar ederse Yaver ile inceleyebilirsin.'
    if state == 'boot' and not row.get('known') and row.get('severity') == 'Uyarı':
        row['severity'] = 'Bilgilendirme'
    if state == 'boot' and row.get('severity') == 'Kritik':
        # Seen only while the desktop was starting and never again: worth knowing, not a current emergency.
        row['severity'] = 'Uyarı'
        row['needsAction'] = False
        row['action'] = ('Şu anda tekrar etmiyor. Bununla ilgili bir sorun (ör. ekranda kararma, titreme, çalışmayan '
                         'bir aygıt) görmediysen işlem gerekmez; tekrar ederse Yaver ile inceleyebilirsin.')
    if row.get('severity') == 'Bilgilendirme' and state in ('boot', 'past'):
        # Routine information needs no "is it still happening" annotation.
        row['stateLabel'] = ''
        row['stateNote'] = ''
    row['severityKey'] = _SEVERITY_KEY.get(row['severity'], 'info')
    row['level'] = row['severity']
    return row


def apply_dismissals(rows, marks):
    """Hide events the user removed from the Yaver view; a newer occurrence of the same event shows again.

    Only Yaver' own view changes — the Linux journal is never modified.
    """
    marks = dict(marks or {})
    visible = []
    for row in rows or ():
        mark = marks.get(row.get('groupKey', ''))
        if mark is None:
            visible.append(row)
            continue
        newer = [t for t in (row.get('rawTimestamps') or ()) if float(t) > float(mark)]
        if not newer and float(row.get('lastTs') or 0) <= float(mark):
            continue
        out = dict(row)
        out['newSinceDismiss'] = len(newer) or 1
        visible.append(out)
    return visible


class DismissedEventStore:
    """Profile-local record of event groups the user removed from Sistem Olayları (key -> latest hidden ts)."""

    MAX_KEYS = 600

    def __init__(self, path):
        self.path = Path(path)
        self._marks = {}
        try:
            data = json.loads(self.path.read_text(encoding='utf-8'))
            if isinstance(data, dict):
                self._marks = {str(k): float(v) for k, v in data.items() if isinstance(v, (int, float))}
        except (OSError, ValueError):
            self._marks = {}

    def marks(self):
        return dict(self._marks)

    def dismiss(self, key, last_ts):
        if key:
            self._marks[str(key)] = max(float(last_ts or 0), self._marks.get(str(key), 0.0))
            self._save()

    def dismiss_many(self, items):
        for key, ts in dict(items or {}).items():
            if key:
                self._marks[str(key)] = max(float(ts or 0), self._marks.get(str(key), 0.0))
        self._save()

    def clear(self):
        self._marks = {}
        self._save()

    def _save(self):
        if len(self._marks) > self.MAX_KEYS:
            keep = sorted(self._marks.items(), key=lambda kv: kv[1], reverse=True)[: self.MAX_KEYS]
            self._marks = dict(keep)
        import os
        import tempfile
        self.path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        fd, tmp = tempfile.mkstemp(prefix='.dismissed-', dir=str(self.path.parent))
        try:
            with os.fdopen(fd, 'w', encoding='utf-8') as fh:
                json.dump(self._marks, fh, ensure_ascii=False, sort_keys=True)
            os.chmod(tmp, 0o600)
            os.replace(tmp, self.path)
        except OSError:
            try:
                os.unlink(tmp)
            except OSError:
                pass


def read_system_events(*, limit=60, tz_name=None, runner=None, boot_ts=None):
    """Collect real OS, kernel, driver, and service events from current boot (strictly read-only)."""
    stderr_notes = []
    if boot_ts is None and runner is None:
        boot_ts = _boot_wall_ts()

    query_ok = {}

    def _exec(argv):
        if runner is not None:
            query_ok[tuple(argv)] = True
            return str(runner(argv) or '')
        out, err, ok = _run_readonly_meta(argv)
        query_ok[tuple(argv)] = ok
        if err:
            low_err = err.lower()
            if 'not seeing messages from other users' in low_err or 'insufficient permissions' in low_err or 'permission denied' in low_err:
                stderr_notes.append('Kullanıcı yetkisi nedeniyle sistem geneli veya diğer kullanıcılara ait bazı günlükler journalctl çıktısında yer almayabilir.')
        return out

    raw_items = []
    now_dt = datetime.now(timezone.utc)
    now_iso = now_dt.isoformat()
    now_ts = now_dt.timestamp()

    # 1. Failed systemd units (real service failures)
    sys_failed_cmd = ['/usr/bin/systemctl', '--failed', '--no-legend', '--plain']
    user_failed_cmd = ['/usr/bin/systemctl', '--user', '--failed', '--no-legend', '--plain']
    failed_out = _exec(sys_failed_cmd)
    user_failed_out = _exec(user_failed_cmd)
    # Without both answers Yaver cannot tell whether a logged failure is still current.
    failed_state_known = bool(query_ok.get(tuple(sys_failed_cmd)) and query_ok.get(tuple(user_failed_cmd)))
    currently_failed = set()
    for blob in (failed_out, user_failed_out):
        for line in blob.splitlines():
            parts = [p for p in line.replace('●', ' ').split() if p != '*']
            if parts:
                currently_failed.add(parts[0])
    for line in failed_out.splitlines():
        parts = [p for p in line.replace('●', ' ').split() if p != '*']
        if not parts:
            continue
        unit = parts[0]
        if not unit:
            continue
        clean_unit = sanitize_journal_text(unit)
        raw_line = sanitize_journal_text(line)[:500]
        full_sec = _format_local_datetime_seconds(now_iso, tz_name=tz_name)
        raw_items.append({
            'ts': now_ts,
            'time': format_local_time(now_iso, tz_name=tz_name),
            'date': format_local_date(now_iso, tz_name=tz_name),
            'fullTime': format_local_datetime(now_iso, tz_name=tz_name),
            'fullTimeSec': full_sec,
            'group_key': f'systemd:failed:{unit}',
            'unit': unit,
            'title': f'Başarısız sistem servisi: {clean_unit}',
            'description': f'{clean_unit} servisi çalışırken hata vererek başarısız duruma geçti.',
            'severity': 'Kritik',
            'category': 'Servis',
            'action': 'Servis kaydını teknik ayrıntılardan kontrol edebilir veya Yaver ile salt okunur analiz isteyebilirsin.',
            'needsAction': True,
            'known': True,
            'source': clean_unit,
            'rawLine': raw_line,
            'stampedRawLine': f'[{full_sec}] {raw_line}',
        })

    # 2. Current-boot kernel, driver, desktop, and service warnings/errors (bounded)
    raw_journal = _exec([
        '/usr/bin/journalctl', '-b', '-p', 'warning..emerg',
        '-n', str(_JOURNAL_MAIN_LIMIT), '--output=json', '--no-pager',
    ])
    # 2b. Bounded complementary user-session & high-priority system slices so repetitive kernel firewall
    # drops ([UFW BLOCK]) never crowd out relevant KWin/PipeWire/service/error diagnostics.
    raw_user_journal = _exec([
        '/usr/bin/journalctl', '--user', '-b', '-p', 'warning..emerg',
        '-n', '80', '--output=json', '--no-pager',
    ])
    raw_err_journal = _exec([
        '/usr/bin/journalctl', '-b', '-p', 'err..emerg',
        '-n', '80', '--output=json', '--no-pager',
    ])
    # 3. Recent limine-snapper-sync service events (boot/snapshot visibility)
    raw_limine = _exec([
        '/usr/bin/journalctl', '-b', '-u', 'limine-snapper-sync.service',
        '-n', str(_JOURNAL_LIMINE_LIMIT), '--output=json', '--no-pager',
    ])

    main_json_lines = sum(1 for ln in raw_journal.splitlines() if ln.strip().startswith('{'))
    user_json_lines = sum(1 for ln in raw_user_journal.splitlines() if ln.strip().startswith('{'))
    err_json_lines = sum(1 for ln in raw_err_journal.splitlines() if ln.strip().startswith('{'))
    limine_json_lines = sum(1 for ln in raw_limine.splitlines() if ln.strip().startswith('{'))
    scope_limits = [
        f'Mevcut açılış (-b): journalctl warning..emerg (en fazla son {_JOURNAL_MAIN_LIMIT} kayıt; okunan: {main_json_lines})',
        f'kullanıcı oturumu warning..emerg (en fazla 80; okunan: {user_json_lines}), sistem err..emerg (en fazla 80; okunan: {err_json_lines})',
        f'limine-snapper-sync.service (en fazla son {_JOURNAL_LIMINE_LIMIT} kayıt; okunan: {limine_json_lines}) ve başarısız systemd birimleri',
    ]
    if main_json_lines >= _JOURNAL_MAIN_LIMIT:
        scope_limits.append(
            f'Saklama/okuma sınırı: warning..emerg sorgusu son {_JOURNAL_MAIN_LIMIT} kayıt üst sınırına ulaştı; yineleyen güvenlik duvarı satırlarının kritik teşhisleri gizlememesi için kullanıcı ve err..emerg kesitleri ayrıca okundu.'
        )
    if limine_json_lines >= _JOURNAL_LIMINE_LIMIT:
        scope_limits.append(
            f'Saklama/okuma sınırı: limine-snapper-sync.service sorgusu son {_JOURNAL_LIMINE_LIMIT} kayıt üst sınırına ulaştı.'
        )
    for note in dict.fromkeys(stderr_notes):
        scope_limits.append(f'Erişim sınırı: {note}')
    scope_limits_text = ' · '.join(scope_limits)

    seen_cursors: set[str] = set()
    for blob in (raw_journal, raw_user_journal, raw_err_journal, raw_limine):
        for line in blob.splitlines():
            line = line.strip()
            if not line.startswith('{'):
                continue
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            cursor = str(rec.get('__CURSOR') or '')
            if cursor:
                if cursor in seen_cursors:
                    continue
                seen_cursors.add(cursor)
            msg = rec.get('MESSAGE')
            if isinstance(msg, list):
                msg = bytes(msg).decode('utf-8', errors='replace')
            msg = str(msg or '').strip()
            if not msg:
                continue
            ident = str(rec.get('SYSLOG_IDENTIFIER') or rec.get('_COMM') or '')
            unit = str(rec.get('_SYSTEMD_UNIT') or '')
            prio = str(rec.get('PRIORITY') or '6')
            classified = _classify_os_event(ident, unit, msg, prio)
            if not classified:
                continue
            usec = rec.get('__REALTIME_TIMESTAMP')
            try:
                ts_sec = int(usec) / 1_000_000.0
                iso = datetime.fromtimestamp(ts_sec, tz=timezone.utc).isoformat()
            except (TypeError, ValueError, OSError):
                ts_sec = 0.0
                iso = now_iso
            src_label = unit or ident or 'sistem'
            raw_line = sanitize_journal_text(f'{src_label}: {msg}')[:520]
            full_sec = _format_local_datetime_seconds(iso, tz_name=tz_name)
            raw_items.append({
                'ts': ts_sec,
                'time': format_local_time(iso, tz_name=tz_name),
                'date': format_local_date(iso, tz_name=tz_name),
                'fullTime': format_local_datetime(iso, tz_name=tz_name),
                'fullTimeSec': full_sec,
                'group_key': classified['group_key'],
                'unit': classified.get('unit', ''),
                'title': classified['title'],
                'description': classified['description'],
                'severity': classified['severity'],
                'category': classified['category'],
                'action': classified['action'],
                'needsAction': bool(classified['needs_action']),
                'known': bool(classified['known']),
                'source': _clean_source_name(ident, unit),
                'rawLine': raw_line,
                'stampedRawLine': f'[{full_sec}] {raw_line}',
            })

    # Newest first so the first item in each group captures the latest timestamp ("son görülme").
    raw_items.sort(key=lambda r: r['ts'], reverse=True)
    grouped = []
    seen_index = {}
    for row in raw_items:
        key = row['group_key']
        if key in seen_index:
            entry = grouped[seen_index[key]]
            entry['count'] += 1
            if _SEVERITY_ORDER.get(row['severity'], 9) < _SEVERITY_ORDER.get(entry['severity'], 9):
                entry['severity'] = row['severity']
                entry['severityKey'] = _SEVERITY_KEY.get(row['severity'], 'info')
                entry['level'] = row['severity']
                entry['needsAction'] = entry['needsAction'] or row['needsAction']
            entry['_raw_entries'].append((row['ts'], row['fullTimeSec'], row['stampedRawLine']))
            if row.get('unit') and not entry.get('unit'):
                entry['unit'] = row['unit']
            if row['ts'] > 0 and (entry['_first_ts'] == 0 or row['ts'] < entry['_first_ts']):
                entry['_first_ts'] = row['ts']
                entry['firstSeenSec'] = row['fullTimeSec']
            continue
        if len(grouped) >= limit:
            continue
        seen_index[key] = len(grouped)
        grouped.append({
            '_ts': row['ts'],
            '_first_ts': row['ts'],
            '_raw_entries': [(row['ts'], row['fullTimeSec'], row['stampedRawLine'])],
            'time': row['time'],
            'date': row['date'],
            'fullTime': row['fullTime'],
            'lastSeen': row['fullTime'],
            'lastSeenSec': row['fullTimeSec'],
            'firstSeenSec': row['fullTimeSec'],
            'title': row['title'],
            'description': row['description'],
            'severity': row['severity'],
            'severityKey': _SEVERITY_KEY.get(row['severity'], 'info'),
            'level': row['severity'],
            'category': row['category'],
            'action': row['action'],
            'needsAction': row['needsAction'],
            'known': row['known'],
            'source': row['source'],
            'unit': row.get('unit', ''),
            'groupKey': key,
            'count': 1,
            'scopeLimits': scope_limits_text,
        })

    # Order by severity (Kritik -> Uyarı -> Bilgilendirme), then newest first
    grouped.sort(key=lambda r: (_SEVERITY_ORDER.get(r['severity'], 9), -r['_ts']))

    result = []
    for row in grouped:
        raw_tuples = row.pop('_raw_entries')
        first_ts = row.pop('_first_ts', 0.0)
        last_ts = row.pop('_ts', 0.0)
        # Keep chronological order (oldest -> newest) for full technical trace; newest-first preview for UI.
        full_lines = [line for _, _, line in sorted(raw_tuples, key=lambda x: x[0])]
        preview_lines = [line for _, _, line in raw_tuples[:_UI_RAW_PREVIEW_LIMIT]]
        ui_raw_block = '\n'.join(preview_lines)
        if len(full_lines) > len(preview_lines):
            ui_raw_block += (
                f'\n… (Arayüzde son {len(preview_lines)} / {len(full_lines)} ham kayıt gösteriliyor; '
                f'"Tümünü kopyala" tüm {len(full_lines)} ham kaydı kesintisiz aktarır.)'
            )
        row['rawTimestamps'] = sorted(t for t, _, _ in raw_tuples)
        row['rawEntries'] = full_lines
        row['rawCount'] = len(full_lines)
        row['rawFullLog'] = '\n'.join(full_lines)
        row['rawLog'] = ui_raw_block
        row['detail'] = ui_raw_block
        row['firstTs'] = first_ts
        row['lastTs'] = last_ts
        row['summary'] = f"{row['title']} (×{row['count']})" if row['count'] > 1 else row['title']
        _apply_event_state(row, currently_failed=currently_failed if failed_state_known else None,
                           boot_ts=boot_ts, now_ts=now_ts)
        result.append(row)
    result.sort(key=lambda r: (_SEVERITY_ORDER.get(r['severity'], 9), r.get('state') != 'active', -float(r.get('lastTs') or 0)))
    return result


def summarize_system_events(events):
    """Build a concise Turkish top-level system health summary strictly scoped to the inspected log range."""
    rows = list(events or [])
    critical = [r for r in rows if r.get('severity') == 'Kritik']
    warning = [r for r in rows if r.get('severity') == 'Uyarı']
    info = [r for r in rows if r.get('severity') == 'Bilgilendirme']
    raw_total = sum(int(r.get('rawCount') or len(r.get('rawEntries') or ()) or r.get('count') or 1) for r in rows)

    valid_first = [(float(r.get('firstTs') or 0), str(r.get('firstSeenSec') or r.get('lastSeen') or '')) for r in rows if r.get('firstSeenSec') or r.get('lastSeen')]
    valid_last = [(float(r.get('lastTs') or 0), str(r.get('lastSeenSec') or r.get('lastSeen') or '')) for r in rows if r.get('lastSeenSec') or r.get('lastSeen')]
    pos_first = [x for x in valid_first if x[0] > 0]
    pos_last = [x for x in valid_last if x[0] > 0]
    time_start = min(pos_first, key=lambda x: x[0])[1] if pos_first else (valid_first[0][1] if valid_first else '')
    time_end = max(pos_last, key=lambda x: x[0])[1] if pos_last else (valid_last[0][1] if valid_last else '')
    scope_limits = next((str(r.get('scopeLimits') or '') for r in rows if r.get('scopeLimits')), '')
    range_prefix = (
        f'İncelenen günlük kapsamına göre ({time_start} — {time_end} · {len(rows)} gruplanmış olay, {raw_total} ham kayıt)'
        if time_start and time_end
        else f'İncelenen açılış günlükleri kapsamında ({len(rows)} gruplanmış olay, {raw_total} ham kayıt)'
    )

    active_warning = [r for r in warning if r.get('state', 'active') == 'active']
    settled = [r for r in warning + critical if r.get('state', 'active') != 'active']
    if critical:
        status = 'İncelenen günlüklerde dikkat gerektiren olaylar var'
        tone = 'error'
        summary = (
            f'{range_prefix}: {len(critical)} kritik olay, {len(warning)} uyarı ve '
            f'{len(info)} bilgilendirme kaydedildi. Kritik olayları incelemen önerilir.'
        )
    elif warning and not active_warning:
        status = 'Etkin bir sorun görünmüyor · Çözülmüş veya geçici uyarılar var'
        tone = 'success'
        summary = (
            f'{range_prefix}: kritik sistem hatası yok. {len(settled)} uyarı çözülmüş, yalnızca açılışta görülmüş '
            f'veya geçmişte kalmış durumda; {len(info)} rutin bilgilendirme gruplanarak listelendi.'
        )
    elif warning:
        status = 'İncelenen günlüklerde kritik hata yok · İzlenebilir uyarılar var'
        tone = 'warning'
        summary = (
            f'{range_prefix}: kritik sistem hatası görünmüyor. {len(warning)} uyarı ve '
            f'{len(info)} rutin bilgilendirme gruplanarak listelendi.'
        )
    elif info:
        status = 'İncelenen günlüklerde sistem kararlı görünüyor'
        tone = 'success'
        summary = (
            f'{range_prefix}: kritik hata veya uyarı kaydedilmedi. Yalnızca {len(info)} rutin bilgilendirme bulunuyor.'
        )
    else:
        status = 'İncelenen günlüklerde kayıtlı olay bulunmuyor'
        tone = 'success'
        summary = 'İncelenen açılış günlükleri kapsamında kaydedilmiş sistem, çekirdek veya servis olayı bulunmuyor.'

    highlights = []
    for row in (critical + warning + info)[:3]:
        title = str(row.get('title') or '').strip()
        if not title:
            continue
        cnt = int(row.get('count') or 1)
        seen = str(row.get('time') or '').strip()
        suffix_parts = []
        if cnt > 1:
            suffix_parts.append(f'{cnt} kez')
        if seen:
            suffix_parts.append(f'son: {seen}')
        suffix = f' ({", ".join(suffix_parts)})' if suffix_parts else ''
        highlights.append(f'{row.get("severity", "Bilgi")}: {title}{suffix}')

    return {
        'status': status,
        'tone': tone,
        'summary': summary,
        'highlights': highlights,
        'totalCount': len(rows),
        'rawCount': raw_total,
        'criticalCount': len(critical),
        'warningCount': len(warning),
        'infoCount': len(info),
        'activeWarningCount': len(active_warning),
        'settledCount': len(settled),
        'timeRangeStart': time_start,
        'timeRangeEnd': time_end,
        'scopeLimits': scope_limits,
    }


_UNIT_SHOW_PROPS = 'LoadState,ActiveState,SubState,Result,NRestarts,ExecMainStatus,Description'


def _unit_scope(event):
    """User units are logged by the user manager (user@UID.service) or come from the user journal."""
    raw = ' '.join(str(x) for x in (event.get('rawEntries') or [])[-3:])
    return 'user' if re.search(r'\buser@\d+\.service:', raw) else 'system'


def analyze_system_event(event, *, runner=None, now_ts=None):
    """Read-only local root-cause analysis of one grouped Sistem Olayları entry.

    Collects independent live evidence (current unit state, neighbouring journal lines, recurrence) and
    decides whether that evidence is enough to explain the event without a model. Never changes anything.
    Returns {conclusive, verdict, evidence: [str], context: [str], text}.
    """
    run = runner or (lambda argv: _run_readonly(argv, timeout=3.0))
    now_ts = float(now_ts or datetime.now(timezone.utc).timestamp())
    title = str(event.get('title') or 'Sistem olayı')
    unit = str(event.get('unit') or '')
    state = str(event.get('state') or 'active')
    severity = str(event.get('severity') or 'Bilgilendirme')
    known = bool(event.get('known'))
    count = int(event.get('count') or 1)
    evidence = []
    verdict = ''
    conclusive = False

    first, last = str(event.get('firstSeenSec') or ''), str(event.get('lastSeenSec') or '')
    if count > 1:
        evidence.append(f'Bu açılışta {count} kez kaydedildi ({first} — {last}).')
    else:
        evidence.append(f'Bu açılışta bir kez kaydedildi ({last or first}).')
    if event.get('stateNote'):
        evidence.append(str(event['stateNote']))

    unit_state = {}
    if unit:
        scope = _unit_scope(event)
        argv = ['/usr/bin/systemctl'] + (['--user'] if scope == 'user' else []) + [
            'show', unit, f'--property={_UNIT_SHOW_PROPS}', '--no-pager']
        for line in str(run(argv) or '').splitlines():
            if '=' in line:
                k, v = line.split('=', 1)
                unit_state[k.strip()] = v.strip()
        if unit_state:
            act, sub, res = unit_state.get('ActiveState', ''), unit_state.get('SubState', ''), unit_state.get('Result', '')
            load = unit_state.get('LoadState', '')
            evidence.append(
                f'Servisin şu anki durumu ({"kullanıcı" if scope == "user" else "sistem"}): '
                f'{act or "?"}/{sub or "?"}, son sonuç: {res or "?"}'
                + (f', yeniden başlatma sayısı: {unit_state.get("NRestarts")}' if unit_state.get('NRestarts') not in (None, '', '0') else '')
                + (', birim artık yüklü değil (geçici D-Bus birimi)' if load == 'not-found' else '') + '.'
            )
        else:
            evidence.append('Servisin güncel durumu okunamadı.')

    context = []
    ts = float(event.get('lastTs') or 0)
    if ts > 0:
        for extra in ([], ['--user']):
            out = run(['/usr/bin/journalctl', *extra, '-b', '--since', f'@{ts - 3:.0f}', '--until', f'@{ts + 3:.0f}',
                       '-o', 'short-iso', '-n', '14', '--no-pager'])
            for line in str(out or '').splitlines():
                line = line.strip()
                if line and not line.startswith('--') and line not in context:
                    context.append(sanitize_journal_text(line)[:240])
        context = context[-16:]

    unit_failed_now = unit_state.get('ActiveState') == 'failed'
    unit_ok_now = unit_state.get('ActiveState') in ('active', 'inactive', 'activating') or unit_state.get('LoadState') == 'not-found'
    if unit and unit_failed_now:
        verdict = (f'{_friendly_unit_name(unit)} şu anda da başarısız durumda. Bu güncel bir sorun; nedeni için '
                   'servis günlüğünün ayrıntılı incelenmesi gerekir.')
        conclusive = False
    elif unit and unit_ok_now and state in ('resolved', 'boot', 'past'):
        verdict = (f'{_friendly_unit_name(unit)} hata ile kapanmış, ancak şu anda başarısız durumda değil. '
                   'Etkin bir sorun yok; tekrar ederse yeniden incelemek yeterli.')
        conclusive = True
    elif known and severity == 'Bilgilendirme':
        verdict = 'Bu kayıt bilinen ve zararsız bir sistem davranışı. ' + str(event.get('description') or '')
        conclusive = True
    elif known and state in ('boot', 'past', 'resolved'):
        verdict = ('Bilinen bir kayıt türü; yalnızca ' + ('açılış sırasında' if state == 'boot' else 'geçmişte')
                   + ' görüldü ve şu anda tekrarlanmıyor. ' + str(event.get('description') or ''))
        conclusive = True
    else:
        verdict = ('Yerel kanıt bu kaydın nedenini kesinleştirmek için yeterli değil.' if not known else
                   'Kayıt türü biliniyor ancak hâlâ tekrarlandığı için ayrıntılı inceleme gerekiyor.')
        conclusive = False

    lines = [f'**{title}**', '', f'**Sonuç:** {verdict}', '', '**Yerel kanıtlar:**']
    lines += [f'- {e}' for e in evidence]
    if context:
        lines += ['', '**Olay anındaki çevre kayıtlar (±3 sn):**', '```text', *context[-8:], '```']
    if conclusive:
        lines += ['', 'Bu analiz bilgisayardaki gerçek durum okunarak yerel olarak yapıldı; model kotası kullanılmadı '
                  've hiçbir sistem ayarı değiştirilmedi.']
    return {'conclusive': conclusive, 'verdict': verdict, 'evidence': evidence, 'context': context,
            'unitState': unit_state, 'text': '\n'.join(lines)}
