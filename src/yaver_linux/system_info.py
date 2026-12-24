"""Bounded read-only inventory; no identifiers, user files or command execution from AI."""
from datetime import datetime
import json
import os
import re
import platform
from pathlib import Path
import shutil
import subprocess
import time
import psutil
from PySide6.QtCore import qVersion
from .telemetry import read_text, system_root
from .time_format import TURKEY_TZ

# Strictly allowlisted unprivileged DMI identity files (NEVER serial numbers, UUIDs, or asset tags).
_SAFE_DMI_FILES = (
    'board_vendor',
    'board_name',
    'board_version',
    'bios_vendor',
    'bios_version',
    'bios_date',
    'bios_release',
    'sys_vendor',
    'product_name',
    'product_version',
)
_PLACEHOLDER_DMI_VALUES = frozenset({
    '', 'default string', 'to be filled by o.e.m.', 'not specified',
    'system product name', 'system manufacturer', 'none', 'n/a', 'unknown',
})


_EMMC_SERVICE_AREA = re.compile(r'mmcblk\d+(?:boot\d+|rpmb)')  # firmware areas of the eMMC chip, not disks


def _clean_dmi_value(raw: str) -> str:
    val = ' '.join(str(raw or '').strip().split())[:120]
    if val.casefold() in _PLACEHOLDER_DMI_VALUES:
        return ''
    return val


def read_dmi_identity(dmi_root: Path = Path('/sys/class/dmi/id')) -> dict:
    """Read safe, unprivileged motherboard & BIOS/UEFI metadata from sysfs DMI without serials/UUIDs."""
    collected_at = datetime.now(TURKEY_TZ).isoformat(timespec='seconds')
    fields: dict[str, str] = {}
    readable_files: list[str] = []
    unavailable_files: list[str] = []
    if dmi_root.is_dir():
        for fname in _SAFE_DMI_FILES:
            fpath = dmi_root / fname
            try:
                if fpath.is_file():
                    val = _clean_dmi_value(fpath.read_text(encoding='utf-8', errors='ignore'))
                    fields[fname] = val
                    if val:
                        readable_files.append(fname)
                    else:
                        unavailable_files.append(fname)
                else:
                    fields[fname] = ''
                    unavailable_files.append(fname)
            except OSError:
                fields[fname] = ''
                unavailable_files.append(fname)
    else:
        for fname in _SAFE_DMI_FILES:
            fields[fname] = ''
            unavailable_files.append(fname)

    uefi_dir = Path('/sys/firmware/efi')
    boot_mode = 'UEFI' if uefi_dir.is_dir() else 'Legacy BIOS / doğrulanamadı'

    board_parts = [fields['board_vendor'], fields['board_name']]
    board_display = ' '.join(p for p in board_parts if p)
    if fields['board_version'] and fields['board_version'] not in board_display:
        board_display = f"{board_display} (Revizyon: {fields['board_version']})".strip()

    bios_parts = [fields['bios_vendor'], fields['bios_version']]
    bios_display = ' '.join(p for p in bios_parts if p)
    if fields['bios_date']:
        bios_display = f"{bios_display} ({fields['bios_date']})".strip()

    return {
        'available': bool(readable_files),
        'source': str(dmi_root),
        'collected_at': collected_at,
        'motherboard': {
            'available': bool(fields['board_vendor'] or fields['board_name']),
            'vendor': fields['board_vendor'],
            'model': fields['board_name'],
            'revision': fields['board_version'],
            'display': board_display or 'Üretici anakart adını BIOS’a yazmamış',
            'source': str(dmi_root),
            'uncertainty': '' if fields['board_version'] else 'Anakart revizyonu (board_version) DMI içinde belirtilmemiş.',
        },
        'bios': {
            'available': bool(fields['bios_vendor'] or fields['bios_version']),
            'vendor': fields['bios_vendor'],
            'version': fields['bios_version'],
            'date': fields['bios_date'],
            'release': fields['bios_release'],
            'boot_mode': boot_mode,
            'display': bios_display or 'Bilinmiyor',
            'source': str(dmi_root),
            'uncertainty': '' if (fields['bios_version'] and fields['bios_date']) else 'BIOS sürümü veya tarihi DMI içinde eksik.',
        },
        'system_product': {
            'vendor': fields['sys_vendor'],
            'name': fields['product_name'],
            'version': fields['product_version'],
            'display': ' '.join(dict.fromkeys(p for p in (fields['sys_vendor'], fields['product_name']) if p)),
        },
        'readable_fields': readable_files,
        'unavailable_fields': unavailable_files,
    }


def _run_readonly_cmd(argv: list[str], *, timeout_s: float = 3.0) -> tuple[bool, str]:
    binary = Path(argv[0])
    if not binary.is_absolute() or not binary.is_file():
        return False, ''
    env = {'PATH': '/usr/bin:/bin', 'LC_ALL': 'C.UTF-8'}
    for k in ('HOME', 'XDG_RUNTIME_DIR', 'DBUS_SESSION_BUS_ADDRESS'):
        if k in os.environ:
            env[k] = os.environ[k]
    try:
        res = subprocess.run(
            argv,
            capture_output=True,
            text=True,
            timeout=timeout_s,
            env=env,
            cwd='/',
            shell=False,
        )
        return res.returncode == 0, res.stdout
    except (OSError, subprocess.TimeoutExpired):
        return False, ''


def read_cpu_identity() -> dict:
    """Collect structured CPU identity, topology, and architecture from procfs and lscpu."""
    collected_at = datetime.now(TURKEY_TZ).isoformat(timespec='seconds')
    model_name = ''
    vendor = ''
    try:
        for ln in Path('/proc/cpuinfo').read_text(encoding='utf-8', errors='ignore').splitlines():
            if not model_name and ln.startswith('model name'):
                model_name = ln.split(':', 1)[1].strip()
            elif not vendor and ln.startswith('vendor_id'):
                vendor = ln.split(':', 1)[1].strip()
            if model_name and vendor:
                break
    except OSError:
        pass

    lscpu_map: dict[str, str] = {}
    ok_lscpu, out_lscpu = _run_readonly_cmd(['/usr/bin/lscpu', '-J'], timeout_s=3.0)
    if ok_lscpu and out_lscpu.strip():
        try:
            data = json.loads(out_lscpu)
            for item in data.get('lscpu', []):
                if isinstance(item, dict):
                    k = str(item.get('field') or '').rstrip(':').strip().casefold()
                    v = str(item.get('data') or '').strip()
                    if k and v:
                        lscpu_map[k] = v
        except (ValueError, TypeError):
            pass

    model_name = model_name or lscpu_map.get('model name', '') or platform.processor() or ''
    vendor = vendor or lscpu_map.get('vendor id', '')
    arch = lscpu_map.get('architecture', '') or platform.machine()
    phys_cores = psutil.cpu_count(logical=False)
    log_threads = psutil.cpu_count(logical=True)
    freq = None
    try:
        freq = psutil.cpu_freq()
    except (OSError, RuntimeError, AttributeError):
        freq = None

    return {
        'available': bool(model_name),
        'model': model_name or 'Doğrulanamadı',
        'vendor': vendor,
        'architecture': arch,
        'physical_cores': phys_cores,
        'logical_threads': log_threads,
        'sockets': lscpu_map.get('socket(s)', ''),
        'l3_cache': lscpu_map.get('l3', ''),
        'virtualization': lscpu_map.get('virtualization', ''),
        'current_mhz': round(freq.current, 0) if freq and getattr(freq, 'current', 0) else None,
        'max_mhz': round(freq.max, 0) if freq and getattr(freq, 'max', 0) else None,
        'source': '/proc/cpuinfo + lscpu' if ok_lscpu else '/proc/cpuinfo',
        'collected_at': collected_at,
        'uncertainty': '' if model_name else 'İşlemci modeli /proc/cpuinfo veya lscpu üzerinden okunamadı.',
    }


def _parse_hwmon_temp_c(path: Path) -> float | None:
    """Read a Linux hwmon millidegree-Celsius sysfs file, filtering out physically invalid sentinels (e.g. 65261.85 C)."""
    raw = read_text(path, '')
    if not raw:
        return None
    try:
        val_c = int(raw) / 1000.0
    except ValueError:
        return None
    if val_c <= -50.0 or val_c >= 200.0:
        return None
    return round(val_c, 1)


def read_hwmon_thermal_sensors(hwmon_root: Path = Path('/sys/class/hwmon')) -> list[dict]:
    """Read hardware thermal sensors with device-reported thresholds (max/crit/emergency) and explicit uncertainty."""
    sensors: list[dict] = []
    if not hwmon_root.is_dir():
        return sensors
    for hw in sorted(hwmon_root.glob('hwmon*')):
        chip = read_text(hw / 'name', hw.name)
        for tfile in sorted(hw.glob('temp*_input')):
            temp_c = _parse_hwmon_temp_c(tfile)
            if temp_c is None:
                continue
            prefix = tfile.name[:-6]  # strip _input
            label = read_text(hw / f'{prefix}_label', prefix)
            max_c = _parse_hwmon_temp_c(hw / f'{prefix}_max')
            crit_c = _parse_hwmon_temp_c(hw / f'{prefix}_crit')
            emerg_c = _parse_hwmon_temp_c(hw / f'{prefix}_emergency')
            # Detect whether raw _max/_crit existed as an out-of-range sentinel (e.g. NVMe 65261.85 C)
            raw_max_exists = (hw / f'{prefix}_max').is_file()
            raw_crit_exists = (hw / f'{prefix}_crit').is_file()
            has_device_threshold = (max_c is not None) or (crit_c is not None) or (emerg_c is not None)
            if has_device_threshold:
                threshold_source = 'device_hwmon'
                uncertainty = ''
            elif raw_max_exists or raw_crit_exists:
                threshold_source = 'uncalibrated_sentinel'
                uncertainty = 'Cihazın sysfs eşik kaydı geçersiz/kalibre edilmemiş aralıkta; güvenli üst sınır donanım tarafından doğrulanamıyor.'
            else:
                threshold_source = 'unknown'
                uncertainty = 'Bu sensör için sürücü/donanım tarafından paylaşılan sıcaklık eşiği yok; değerlendirme kesin donanım sınırına dayanmıyor.'
            sensors.append({
                'hwmon': hw.name,
                'chip': chip,
                'sensor': prefix,
                'label': label,
                'temp_c': temp_c,
                'max_c': max_c,
                'crit_c': crit_c,
                'emergency_c': emerg_c,
                'threshold_source': threshold_source,
                'uncertainty': uncertainty,
            })
    return sensors


def cpu_zone_temp(root: Path = Path('/sys/class/thermal')) -> float | None:
    """Processor temperature from the kernel's thermal zones, for computers whose processor driver offers no hwmon sensor."""
    found = {}
    for zone in root.glob('thermal_zone*'):
        kind, value = read_text(zone / 'type', '').lower().replace('-', '_'), _parse_hwmon_temp_c(zone / 'temp')
        if value is not None and value > 0:
            found.setdefault(kind, value)
    return next((v for want in ('x86_pkg_temp', 'cpu_thermal', 'cpu', 'soc_thermal', 'tcpu', 'b0d4', 'acpitz')
                 for kind, v in found.items() if kind.startswith(want)), None)


def sensor_tree(sysclass: Path = Path('/sys/class')) -> dict[str, dict]:
    """What `sensors -j` prints, read directly from sysfs: chip -> label -> {temp1_input: 41.0}. That command belongs to a package
    (lm-sensors) many distributions do not install, and without it every temperature was missing (Debian 13)."""
    tree: dict[str, dict] = {}
    for hw in sorted((sysclass / 'hwmon').glob('hwmon*')):
        chip = tree.setdefault(f"{read_text(hw / 'name', hw.name)}-{hw.name}", {})
        for path in sorted(hw.glob('*_*')):
            m = re.fullmatch(r'((temp|fan|power)\d+)_(input|average|cap|max|crit)', path.name)
            if not m:
                continue
            raw = read_text(path, '')
            try:
                value = int(raw) / {'temp': 1000, 'fan': 1, 'power': 1_000_000}[m[2]]
            except ValueError:
                continue
            chip.setdefault(read_text(hw / f'{m[1]}_label', m[1]), {})[path.name] = value
    zone = cpu_zone_temp(sysclass / 'thermal')
    if zone is not None and not any(k.startswith(('coretemp', 'k10temp', 'zenpower')) and v for k, v in tree.items()):
        tree['coretemp-thermal_zone'] = {'Package id 0': {'temp1_input': zone}}
    return {k: v for k, v in tree.items() if v}


def sensor_gap(part: str, *, sysclass: Path = Path('/sys/class'), cpuinfo: Path = Path('/proc/cpuinfo')) -> str:
    """Why this temperature is missing: a driver that is not loaded, a permission, or hardware that has no such sensor."""
    if part == 'cpu':
        names = {read_text(hw / 'name', ''): hw for hw in (sysclass / 'hwmon').glob('hwmon*')}
        for name in ('coretemp', 'k10temp', 'zenpower', 'cpu_thermal'):
            if name in names:
                first = next(names[name].glob('temp*_input'), None)
                if first is not None and not os.access(first, os.R_OK):
                    return 'okuma izni yok'
                return 'sensör var ama değer vermiyor (sürücü veya donanım arızası)'
        text = read_text(cpuinfo, '')
        flags = next((line.split(':', 1)[1].split() for line in text.splitlines() if line.startswith('flags')), [])
        if 'hypervisor' in flags:
            return 'sanal makinede sensör yok'
        if 'dtherm' in flags:
            return 'coretemp çekirdek modülü yüklü değil'
        return 'k10temp çekirdek modülü yüklü değil' if 'AuthenticAMD' in text else 'donanım desteği yok'
    if part == 'gpu':
        drivers = {read_text(p / 'uevent', '').split('DRIVER=')[-1].split()[0] for p in (sysclass / 'drm').glob('card[0-9]/device')
                   if 'DRIVER=' in read_text(p / 'uevent', '')}
        return 'tümleşik grafik; ayrı sensörü yok' if drivers and drivers <= {'i915', 'xe'} else 'donanım desteği yok'
    if part == 'nvme' and not any((sysclass / 'nvme').glob('nvme*')):
        return 'bu bilgisayarda NVMe disk yok'
    return 'donanım desteği yok'


_GPU_RENDERER_CACHE: tuple[float, list[dict]] = (0.0, [])


def _collect_gpu_renderer_identities() -> list[dict]:
    """Resolve commercial GPU model names via unprivileged vulkaninfo / glxinfo without hardcoding (60s TTL cache)."""
    global _GPU_RENDERER_CACHE
    now = time.monotonic()
    if _GPU_RENDERER_CACHE[1] and (now - _GPU_RENDERER_CACHE[0]) < 60.0:
        return [dict(item) for item in _GPU_RENDERER_CACHE[1]]
    identities: list[dict] = []
    ok_vk, vk_out = _run_readonly_cmd(['/usr/bin/vulkaninfo', '--summary'], timeout_s=4.0)
    if ok_vk and vk_out.strip():
        cur: dict | None = None
        for raw_ln in vk_out.splitlines():
            ln = raw_ln.strip()
            if ln.startswith('GPU') and ln.endswith(':') and ln[3:-1].isdigit():
                if cur and cur.get('device_name'):
                    identities.append(cur)
                cur = {'source': 'vulkaninfo --summary'}
                continue
            if cur is None or '=' not in ln:
                continue
            k, v = [p.strip() for p in ln.split('=', 1)]
            if k == 'vendorID':
                cur['vendor_id'] = v.lower()
            elif k == 'deviceID':
                cur['device_id'] = v.lower()
            elif k == 'deviceType':
                cur['device_type'] = v
            elif k == 'deviceName':
                cur['device_name'] = v[:160]
                clean = v.split(' (', 1)[0].strip()
                cur['exact_model'] = clean[:140]
            elif k == 'driverName':
                cur['vulkan_driver'] = v[:60]
            elif k == 'driverInfo':
                cur['driver_version'] = v[:100]
        if cur and cur.get('device_name'):
            identities.append(cur)
        # Skip software CPU rasterizers (llvmpipe) when hardware GPUs are present
        hw_only = [i for i in identities if 'CPU' not in str(i.get('device_type', '')).upper() and 'llvmpipe' not in str(i.get('device_name', '')).lower()]
        if hw_only:
            identities = hw_only
    if not identities:
        ok_gl, gl_out = _run_readonly_cmd(['/usr/bin/glxinfo', '-B'], timeout_s=3.5)
        if ok_gl and gl_out.strip():
            rend = ''
            ver = ''
            for raw_ln in gl_out.splitlines():
                ln = raw_ln.strip()
                if ln.startswith('OpenGL renderer string:'):
                    rend = ln.split(':', 1)[1].strip()
                elif ln.startswith('OpenGL version string:'):
                    ver = ln.split(':', 1)[1].strip()
            if rend and 'llvmpipe' not in rend.lower():
                identities.append({
                    'device_name': rend[:160],
                    'exact_model': rend.split(' (', 1)[0].strip()[:140],
                    'driver_version': ver[:100],
                    'source': 'glxinfo -B',
                })
    if identities:
        _GPU_RENDERER_CACHE = (now, [dict(item) for item in identities])
    return identities


def _installed_ram_bytes() -> int | None:
    """Sum public firmware slot sizes only when the entire array is accounted for."""
    cmd = ['/usr/bin/udevadm', 'info', '--query=property', '--path=/sys/devices/virtual/dmi/id']
    count_key = 'MEMORY_ARRAY_NUM_DEVICES'
    ok, raw = _run_readonly_cmd(cmd + ['--property=' + count_key], timeout_s=1.0)
    key, _, value = raw.strip().partition('=')
    if not ok or key != count_key or not value.isdecimal() or len(value) > 3:
        return None
    count = int(value)
    if not 1 <= count <= 256:
        return None
    # Never query identifiers, vendors, serial numbers or asset tags.
    slots = [f'MEMORY_DEVICE_{i}_' for i in range(count)]
    fields = [prefix + suffix for prefix in slots for suffix in ('SIZE', 'PRESENT')]
    ok, raw = _run_readonly_cmd(cmd + ['--property=' + ','.join(fields)], timeout_s=1.0)
    if not ok:
        return None
    props = {}
    for line in raw.splitlines():
        key, _, value = line.partition('=')
        if key not in fields or key in props or not value.isdecimal() or len(value) > 20:
            return None
        props[key] = int(value)
    total = 0
    for prefix in slots:
        present = props.get(prefix + 'PRESENT')
        size = props.get(prefix + 'SIZE', 0)
        if present == 0 and not size:
            continue
        if present not in (None, 1) or not size or size % (1024 ** 2):
            return None
        total += size
    return total or None


def collect_hardware_and_system_inventory(
    *,
    include_usb: bool = True,
    include_audio: bool = True,
    include_network: bool = True,
    include_services: bool = False,
) -> dict:
    """Unified, unprivileged, privacy-safe hardware & OS inventory shared by UI and agent tools.

    NEVER reads serial numbers, product UUIDs, or machine-id. Distinguishes unavailable/privileged
    fields from failed collection and returns explicit per-section provenance and uncertainty.
    """
    collected_at = datetime.now(TURKEY_TZ).isoformat(timespec='seconds')
    cpu = read_cpu_identity()
    dmi = read_dmi_identity()
    try:
        sw = software_info()
    except OSError:
        sw = {'distribution': 'Bilinmiyor', 'packageManager': 'Doğrulanamadı'}
    sw['plasmaVersion'] = plasma_version()
    sw['waylandDisplay'] = os.environ.get('WAYLAND_DISPLAY', '')
    sw['x11Display'] = os.environ.get('DISPLAY', '')

    # GPUs & PCI drivers via sysfs + lspci -nnk
    ok_lspci, lspci_out = _run_readonly_cmd(['/usr/bin/lspci', '-nnk'], timeout_s=3.5)
    gpus: list[dict] = []
    pci_net_adapters: list[str] = []
    pci_audio_adapters: list[str] = []
    if ok_lspci and lspci_out.strip():
        lines = lspci_out.splitlines()
        for i, ln in enumerate(lines):
            if ln.startswith(('\t', ' ')):
                continue
            block = lines[i + 1 : i + 5]
            drv = ''
            for b in block:
                if 'Kernel driver in use:' in b:
                    drv = b.split('Kernel driver in use:', 1)[1].strip()
                    break
            if any(k in ln for k in ('VGA compatible controller', '3D controller', 'Display controller')):
                bdf = ln.split(' ', 1)[0].strip()
                desc = ln.split(': ', 1)[1].strip() if ': ' in ln else ln
                gpus.append({'bdf': bdf, 'name': desc[:180], 'driver': drv or 'bilinmiyor'})
            elif any(k in ln for k in ('Ethernet controller', 'Network controller')):
                desc = ln.split(': ', 1)[1].strip() if ': ' in ln else ln
                pci_net_adapters.append(f"{desc[:140]}" + (f" [sürücü: {drv}]" if drv else ''))
            elif 'Audio device' in ln or 'Multimedia audio' in ln:
                desc = ln.split(': ', 1)[1].strip() if ': ' in ln else ln
                pci_audio_adapters.append(f"{desc[:140]}" + (f" [sürücü: {drv}]" if drv else ''))

    # Enrich GPUs with sysfs DRM VRAM & vendor/device IDs
    drm_gpus: list[dict] = []
    for card in sorted(Path('/sys/class/drm').glob('card[0-9]*')):
        if '-' in card.name:
            continue
        dev = card / 'device'
        if not dev.exists():
            continue
        vram_tot = read_text(dev / 'mem_info_vram_total')
        vram_used = read_text(dev / 'mem_info_vram_used')
        vendor_id = read_text(dev / 'vendor')
        device_id = read_text(dev / 'device')
        bdf = dev.resolve().name if dev.exists() else ''
        entry = {
            'card': card.name,
            'bdf': bdf,
            'pci_id': f"{vendor_id}:{device_id}" if vendor_id and device_id else '',
            'vram_total_gib': round(int(vram_tot) / (1024 ** 3), 2) if vram_tot.isdigit() else None,
            'vram_used_mib': round(int(vram_used) / (1024 ** 2), 1) if vram_used.isdigit() else None,
        }
        drm_gpus.append(entry)
    for g in gpus:
        for dg in drm_gpus:
            if dg['bdf'] and (dg['bdf'].endswith(g['bdf']) or g['bdf'].endswith(dg['bdf'])):
                g.update({k: v for k, v in dg.items() if v is not None and v != ''})

    # Reconcile exact commercial GPU model name from unprivileged Vulkan/OpenGL runtime
    renderer_ids = _collect_gpu_renderer_identities()
    gpu_sources = ['lspci -nnk', '/sys/class/drm']
    if renderer_ids:
        src_lbl = renderer_ids[0].get('source', 'vulkaninfo')
        if src_lbl not in gpu_sources:
            gpu_sources.append(src_lbl)
        for g in gpus:
            g_pci = str(g.get('pci_id') or '').lower()
            matched_r = None
            for r in renderer_ids:
                r_pci = f"{r.get('vendor_id', '')}:{r.get('device_id', '')}".lower()
                if g_pci and r_pci != ':' and g_pci == r_pci:
                    matched_r = r
                    break
            if matched_r is None and len(gpus) == 1 and len(renderer_ids) == 1:
                matched_r = renderer_ids[0]
            if matched_r is not None:
                if matched_r.get('exact_model'):
                    g['exact_model'] = matched_r['exact_model']
                if matched_r.get('device_name'):
                    g['vulkan_device_name'] = matched_r['device_name']
                if matched_r.get('vulkan_driver'):
                    g['vulkan_driver'] = matched_r['vulkan_driver']
                if matched_r.get('driver_version'):
                    g['driver_version'] = matched_r['driver_version']
                g['model_source'] = matched_r.get('source', src_lbl)

    # Installed & usable RAM + honest unprivileged module availability
    vm = psutil.virtual_memory()
    swp = psutil.swap_memory()
    ram = {
        'available': True,
        'usable_gib': round(vm.total / (1024 ** 3), 2),
        'available_gib': round(vm.available / (1024 ** 3), 2),
        'used_gib': round((vm.total - vm.available) / (1024 ** 3), 2),
        'used_percent': round(float(vm.percent), 1),
        'swap_total_gib': round(swp.total / (1024 ** 3), 2),
        'swap_used_gib': round(swp.used / (1024 ** 3), 2),
        'modules': {
            'available': False,
            'reason': 'requires_privileged_dmi',
            'privileged_tool': 'system.privileged_hardware_info',
            'uncertainty': 'Fiziksel RAM modülü üreticisi, parça numarası, DDR türü ve MHz hızı (SMBIOS Type 17) ayrıcalıksız sysfs üzerinden okunamıyor; Root modunda kullanıcı onaylı salt okunur dmidecode (system.privileged_hardware_info, target="ram_dmi") ile doğrulanabilir.',
        },
        'source': '/proc/meminfo (psutil)',
        'collected_at': collected_at,
    }

    installed = _installed_ram_bytes()
    if installed and installed >= vm.total:
        ram['installed_gib'] = round(installed / (1024 ** 3), 3)
        ram['installed_source'] = 'udev (SMBIOS)'

    # Storage devices
    disks = disk_inventory()

    # Network interfaces
    network = {'available': False, 'interfaces': [], 'pci_adapters': pci_net_adapters, 'default_route': '', 'source': 'psutil + ip'}
    if include_network:
        try:
            addrs = psutil.net_if_addrs()
            stats = psutil.net_if_stats()
            ifaces = []
            for name, st in sorted(stats.items()):
                if name == 'lo':
                    continue
                ips = [
                    a.address for a in addrs.get(name, [])
                    if getattr(a.family, 'name', '') in ('AF_INET', 'AF_INET6') and not a.address.startswith('fe80:')
                ]
                ifaces.append({
                    'name': name,
                    'up': bool(st.isup),
                    'speed_mbps': int(st.speed) if st.speed else None,
                    'ips': ips[:3],
                })
            ok_rt, rt_out = _run_readonly_cmd(['/usr/bin/ip', 'route', 'show', 'default'], timeout_s=2.5)
            network = {
                'available': True,
                'interfaces': ifaces,
                'pci_adapters': pci_net_adapters,
                'default_route': rt_out.splitlines()[0].strip() if ok_rt and rt_out.strip() else '',
                'source': 'psutil + lspci + ip',
                'collected_at': collected_at,
            }
        except OSError:
            pass

    # Audio devices, ALSA/sysfs sound card kernel driver bindings (PCI + USB), & active configuration
    sound_cards: list[dict] = []
    asound_map: dict[str, str] = {}
    try:
        asound_p = Path('/proc/asound/cards')
        if asound_p.is_file():
            cur_idx = ''
            for ln in asound_p.read_text(encoding='utf-8', errors='ignore').splitlines():
                s = ln.strip()
                if not s:
                    continue
                if s[0].isdigit() and '[' in s:
                    cur_idx = s.split()[0]
                    asound_map[cur_idx] = s[:160]
                elif cur_idx and cur_idx in asound_map:
                    asound_map[cur_idx] = (asound_map[cur_idx] + ' — ' + s)[:220]
    except OSError:
        pass
    for card_dir in sorted(Path('/sys/class/sound').glob('card[0-9]*')):
        idx = card_dir.name.removeprefix('card')
        if not idx.isdigit():
            continue
        drv_link = card_dir / 'device' / 'driver'
        drv_name = ''
        bus_type = ''
        try:
            if drv_link.exists():
                resolved = drv_link.resolve()
                drv_name = resolved.name
                parts = resolved.parts
                if 'bus' in parts:
                    bi = parts.index('bus')
                    if bi + 1 < len(parts):
                        bus_type = parts[bi + 1]
        except OSError:
            pass
        card_id = read_text(card_dir / 'id')
        sound_cards.append({
            'card': card_dir.name,
            'id': card_id,
            'description': asound_map.get(idx, card_id or card_dir.name),
            'driver': drv_name or 'doğrulanamadı',
            'bus': bus_type or 'bilinmiyor',
            'source': f'/sys/class/sound/{card_dir.name}/device/driver',
        })

    audio: dict = {
        'available': bool(sound_cards or pci_audio_adapters),
        'cards': sound_cards,
        'pci_adapters': pci_audio_adapters,
        'default_sink': '',
        'default_source': '',
        'backend': '',
        'source': '/sys/class/sound + lspci',
    }
    if include_audio:
        ok_wp, wp_out = _run_readonly_cmd(['/usr/bin/wpctl', 'status'], timeout_s=3.0)
        if ok_wp and wp_out.strip():
            sinks: list[str] = []
            sources: list[str] = []
            sec = ''
            def_sink = ''
            def_src = ''
            for ln in wp_out.splitlines():
                if 'Sinks:' in ln:
                    sec = 'sinks'
                    continue
                if 'Sources:' in ln:
                    sec = 'sources'
                    continue
                if any(h in ln for h in ('Filters:', 'Streams:', 'Video', 'Settings')):
                    sec = ''
                    continue
                cleaned = ln.lstrip(' │├└─').strip()
                if not cleaned:
                    continue
                if sec == 'sinks' and '.' in cleaned:
                    sinks.append(cleaned[:120])
                    if cleaned.startswith('*'):
                        def_sink = cleaned.lstrip('* ').strip()[:120]
                elif sec == 'sources' and '.' in cleaned:
                    sources.append(cleaned[:120])
                    if cleaned.startswith('*'):
                        def_src = cleaned.lstrip('* ').strip()[:120]
            audio = {
                'available': True,
                'backend': 'PipeWire / WirePlumber',
                'default_sink': def_sink,
                'default_source': def_src,
                'sinks': sinks[:8],
                'sources': sources[:8],
                'cards': sound_cards,
                'pci_adapters': pci_audio_adapters,
                'source': 'wpctl status + /sys/class/sound + lspci',
                'collected_at': collected_at,
            }
        else:
            ok_pa, pa_out = _run_readonly_cmd(['/usr/bin/pactl', 'info'], timeout_s=3.0)
            if ok_pa and pa_out.strip():
                kv = {}
                for ln in pa_out.splitlines():
                    if ':' in ln:
                        k, v = ln.split(':', 1)
                        kv[k.strip().casefold()] = v.strip()
                audio = {
                    'available': True,
                    'backend': kv.get('server name', 'PulseAudio/PipeWire'),
                    'default_sink': kv.get('default sink', ''),
                    'default_source': kv.get('default source', ''),
                    'cards': sound_cards,
                    'pci_adapters': pci_audio_adapters,
                    'source': 'pactl info + /sys/class/sound + lspci',
                    'collected_at': collected_at,
                }

    # USB devices + bound kernel interface drivers via lsusb & lsusb -t
    usb: dict = {'available': False, 'devices': [], 'driver_tree': [], 'source': 'lsusb'}
    if include_usb:
        ok_usb, usb_out = _run_readonly_cmd(['/usr/bin/lsusb'], timeout_s=3.0)
        ok_ut, ut_out = _run_readonly_cmd(['/usr/bin/lsusb', '-t'], timeout_s=3.0)
        devs = [ln.strip()[:140] for ln in usb_out.splitlines() if ln.strip() and 'root hub' not in ln.casefold()][:24] if ok_usb else []
        drv_lines = [ln.strip()[:140] for ln in ut_out.splitlines() if 'Driver=' in ln and 'root_hub' not in ln][:24] if ok_ut else []
        if devs or drv_lines:
            usb = {
                'available': True,
                'devices': devs,
                'driver_tree': drv_lines,
                'source': 'lsusb + lsusb -t' if ok_ut else 'lsusb',
                'collected_at': collected_at,
            }

    # Key installed driver/firmware packages (read-only pacman -Q)
    drivers_firmware: dict[str, str] = {}
    if Path('/usr/bin/pacman').is_file():
        ok_fw, fw_out = _run_readonly_cmd(
            ['/usr/bin/pacman', '-Q', 'mesa', 'vulkan-radeon', 'vulkan-intel', 'nvidia-utils', 'linux-firmware', 'pipewire'],
            timeout_s=3.0,
        )
        for ln in fw_out.splitlines():
            parts = ln.strip().split(None, 1)
            if len(parts) == 2 and not parts[0].startswith('error'):
                drivers_firmware[parts[0]] = parts[1]

    failed_services: list[str] = []
    if include_services:
        ok_fs, fs_out = _run_readonly_cmd(['/usr/bin/systemctl', '--no-pager', '--plain', '--failed', '--no-legend'], timeout_s=3.0)
        if ok_fs:
            failed_services = [ln.split()[0] for ln in fs_out.splitlines() if ln.strip()][:20]

    return {
        'collected_at': collected_at,
        'cpu': cpu,
        'motherboard': dmi['motherboard'],
        'bios': dmi['bios'],
        'system_product': dmi['system_product'],
        'gpus': {
            'available': bool(gpus or drm_gpus),
            'devices': gpus or drm_gpus,
            'source': ' + '.join(gpu_sources),
            'collected_at': collected_at,
        },
        'ram': ram,
        'storage': {
            'available': bool(disks),
            'devices': disks,
            'source': '/sys/block + psutil',
            'collected_at': collected_at,
        },
        'network': network,
        'audio': audio,
        'usb': usb,
        'os': sw,
        'drivers_firmware': drivers_firmware,
        'failed_services': failed_services,
        'privacy_note': 'Seri numaraları, product_uuid ve /etc/machine-id gizlilik gereği okunmadı.',
    }


def _read_udisks_nvme_smart_attrs(obj_path: str) -> dict:
    """Read unprivileged NVMe SMART attributes via UDisks2 D-Bus SmartGetAttributes (never exposes serials)."""
    import re
    if not obj_path or not obj_path.startswith('/org/freedesktop/UDisks2/drives/'):
        return {}
    if not re.fullmatch(r'/org/freedesktop/UDisks2/drives/[A-Za-z0-9_]+', obj_path):
        return {}
    ok, raw = _run_readonly_cmd(
        ['/usr/bin/busctl', '--system', 'call', 'org.freedesktop.UDisks2', obj_path,
         'org.freedesktop.UDisks2.NVMe.Controller', 'SmartGetAttributes', 'a{sv}', '0'],
        timeout_s=3.0,
    )
    if not ok or not raw.strip():
        return {}
    out: dict = {}
    for key in ('avail_spare', 'spare_thresh', 'percent_used', 'total_data_read', 'total_data_written',
                'power_cycles', 'unsafe_shutdowns', 'media_errors', 'num_err_log_entries',
                'warning_temp_time', 'critical_temp_time'):
        m = re.search(rf'"{key}"\s+[ytquix]\s+(\d+)', raw)
        if m:
            out[key] = int(m.group(1))
    return out


def read_emmc_health(sysblock: Path = Path('/sys/block')) -> list[dict]:
    """Wear of eMMC storage as the drive itself reports it (EXT_CSD life time and pre-end-of-life bytes, which the kernel decodes into
    sysfs). Readable without any privilege and without touching the drive; eMMC has no SMART, so smartctl is never sent to it."""
    drives = []
    for disk in sorted(sysblock.glob('mmcblk*')):
        if not re.fullmatch(r'mmcblk\d+', disk.name):
            continue  # boot and RPMB areas of the same chip
        card, size = disk / 'device', read_text(disk / 'size', '')
        entry: dict = {
            'model': read_text(card / 'name', '') or 'Bilinmiyor', 'device': f'/dev/{disk.name}',
            'size_gib': round(int(size) * 512 / 1024 ** 3, 1) if size.isdigit() else None,
            'collected_at': datetime.now(TURKEY_TZ).isoformat(timespec='seconds'), 'smart_available': False,
        }
        if read_text(card / 'type', '').upper() != 'MMC':
            drives.append({**entry, 'interface': 'SD kart', 'kind': 'sd', 'source': 'sysfs', 'health_gap': 'unsupported',
                           'uncertainty': 'SD kartlar aşınma veya sağlık sayacı sunmaz.'})
            continue
        entry.update(interface='eMMC', kind='emmc', source='sysfs_emmc')
        try:
            life = [int(v, 16) for v in (card / 'life_time').read_text(encoding='ascii').split()]
            eol = int((card / 'pre_eol_info').read_text(encoding='ascii').strip(), 16)
        except PermissionError:
            entry.update(health_gap='permission', uncertainty='eMMC aşınma kaydını okuma izni yok.')
        except (OSError, ValueError):
            entry.update(health_gap='unsupported', uncertainty='Bu eMMC aşınma kaydı sunmuyor (eMMC 5.0 öncesi) veya çekirdek paylaşmıyor.')
        else:
            worst = max((v for v in life if 1 <= v <= 11), default=0)  # two kinds of cells (SLC and MLC); 0 means "not defined"
            entry.update(life_time=life, wear_step=worst or None, pre_eol=eol if eol in (1, 2, 3) else None)
            if worst or eol in (1, 2, 3):
                entry.update(smart_available=True, full_smart_available=True, smart_updated_epoch=int(time.time()), uncertainty='')
            else:
                entry.update(health_gap='unsupported', uncertainty='eMMC aşınma alanları üretici tarafından doldurulmamış.')
        drives.append(entry)
    return drives


def collect_storage_health() -> dict:
    """Collect safe, unprivileged storage SMART/NVMe health via UDisks2 D-Bus and sysfs hwmon.

    NEVER infers SSD health from free disk space, NEVER exposes drive serial numbers,
    and clearly separates verified SMART metrics from fields requiring privileged smartctl/nvme.
    """
    collected_at = datetime.now(TURKEY_TZ).isoformat(timespec='seconds')
    drives: list[dict] = []
    ok_ud, ud_out = _run_readonly_cmd(['/usr/bin/udisksctl', 'dump'], timeout_s=4.0)
    if ok_ud and ud_out.strip():
        cur_obj = ''
        cur_iface = ''
        drive_map: dict[str, dict] = {}
        for ln in ud_out.splitlines():
            if ln.startswith('/org/freedesktop/UDisks2/drives/'):
                cur_obj = ln.rstrip(':').strip()
                cur_iface = ''
                drive_map.setdefault(cur_obj, {'object': cur_obj, 'drive': {}, 'nvme': {}, 'ata': {}})
                continue
            if ln.startswith('/org/freedesktop/UDisks2/'):
                cur_obj = ''
                cur_iface = ''
                continue
            if not cur_obj:
                continue
            stripped = ln.strip()
            if stripped.startswith('org.freedesktop.UDisks2.Drive:'):
                cur_iface = 'drive'
                continue
            if stripped.startswith('org.freedesktop.UDisks2.NVMe.Controller:'):
                cur_iface = 'nvme'
                continue
            if stripped.startswith('org.freedesktop.UDisks2.Drive.Ata:'):
                cur_iface = 'ata'
                continue
            if stripped.startswith('org.freedesktop.UDisks2.'):
                cur_iface = ''
                continue
            if cur_iface and ':' in stripped:
                k, v = stripped.split(':', 1)
                key = k.strip()
                val = v.strip()
                # Privacy: skip Serial / WWN / Id identifiers
                if key.casefold() in ('serial', 'wwn', 'id', 'subsysnqn'):
                    continue
                drive_map[cur_obj][cur_iface][key] = val

        for obj in drive_map.values():
            drv = obj['drive']
            nvme = obj['nvme']
            ata = obj['ata']
            model = drv.get('Model', '')
            if not model and not nvme and not ata:
                continue
            if drv.get('ConnectionBus') == 'sdio':
                continue  # eMMC and SD cards are read from sysfs below; UDisks2 knows no health for them
            turns = drv.get('RotationRate', '')
            size_bytes = int(drv['Size']) if str(drv.get('Size', '')).isdigit() else None
            entry: dict = {
                'model': model or 'Bilinmiyor',
                'kind': 'nvme' if nvme else 'hdd' if turns.isdigit() and int(turns) > 0 else 'ssd' if turns == '0' else 'disk',
                'firmware_revision': drv.get('Revision', ''),
                'size_gib': round(size_bytes / (1024 ** 3), 1) if size_bytes else None,
                'source': 'UDisks2 (ayrıcalıksız D-Bus)',
                'collected_at': collected_at,
            }
            if nvme:
                temp_k = int(nvme['SmartTemperature']) if str(nvme.get('SmartTemperature', '')).isdigit() else None
                temp_c = round(temp_k - 273.15, 1) if temp_k and 200 <= temp_k <= 450 else None
                poh = int(nvme['SmartPowerOnHours']) if str(nvme.get('SmartPowerOnHours', '')).isdigit() else None
                crit_raw = nvme.get('SmartCriticalWarning', '').strip()
                crit_clean = crit_raw in ('', '[]', '0', 'none')
                attrs = _read_udisks_nvme_smart_attrs(obj.get('object', ''))
                wear_pct = attrs.get('percent_used')
                avail_spare = attrs.get('avail_spare')
                spare_thresh = attrs.get('spare_thresh')
                media_errs = attrs.get('media_errors')
                err_log_entries = attrs.get('num_err_log_entries')
                unsafe_shut = attrs.get('unsafe_shutdowns')
                power_cycles = attrs.get('power_cycles')
                warn_temp_time = attrs.get('warning_temp_time')
                crit_temp_time = attrs.get('critical_temp_time')
                written_bytes = attrs.get('total_data_written')
                written_tb = round(written_bytes / (1000 ** 4), 2) if isinstance(written_bytes, int) and written_bytes >= 0 else None
                read_bytes = attrs.get('total_data_read')
                read_tb = round(read_bytes / (1000 ** 4), 2) if isinstance(read_bytes, int) and read_bytes >= 0 else None
                full_nvme = (wear_pct is not None and media_errs is not None)
                entry.update({
                    'interface': 'NVMe',
                    'nvme_revision': nvme.get('NVMeRevision', ''),
                    'smart_available': True,
                    'full_smart_available': full_nvme,
                    'source': 'UDisks2 NVMe SMART (ayrıcalıksız D-Bus)' if full_nvme else 'UDisks2 (ayrıcalıksız D-Bus)',
                    'temperature_c': temp_c,
                    'power_on_hours': poh,
                    'critical_warning': '' if crit_clean else crit_raw,
                    'critical_warning_clean': crit_clean,
                    'selftest_status': nvme.get('SmartSelftestStatus', ''),
                    'smart_updated_epoch': int(nvme['SmartUpdated']) if str(nvme.get('SmartUpdated', '')).isdigit() else None,
                    'wear_percentage_used': wear_pct,
                    'available_spare_pct': avail_spare,
                    'available_spare_threshold_pct': spare_thresh,
                    'media_errors': media_errs,
                    'num_err_log_entries': err_log_entries,
                    'unsafe_shutdowns': unsafe_shut,
                    'power_cycles': power_cycles,
                    'warning_temp_time': warn_temp_time,
                    'critical_temp_time': crit_temp_time,
                    'total_data_written_tb': written_tb,
                    'total_data_read_tb': read_tb,
                    'unavailable_privileged_fields': [] if full_nvme else [
                        'percentage_used (tahmini aşınma)',
                        'available_spare (yedek blok)',
                        'media_errors / data_units_written (ayrıntılı NVMe SMART logu)',
                    ],
                    'uncertainty': '' if full_nvme else 'UDisks2 ayrıcalıksız olarak NVMe kritik uyarı, sıcaklık, çalışma saati ve self-test sonucunu doğruladı; ayrıntılı tahmini aşınma (Percentage Used) ve medya hata sayaçları için root yetkili smartctl/nvme gerekir.',
                })
            elif ata:
                temp_k = int(ata['SmartTemperature']) if str(ata.get('SmartTemperature', '')).isdigit() else None
                temp_c = round(temp_k - 273.15, 1) if temp_k and 200 <= temp_k <= 450 else None
                pos = int(ata['SmartPowerOnSeconds']) if str(ata.get('SmartPowerOnSeconds', '')).isdigit() else None
                failing = str(ata.get('SmartFailing', '')).casefold() == 'true'
                bad_sec = int(ata['SmartNumBadSectors']) if str(ata.get('SmartNumBadSectors', '')).lstrip('-').isdigit() else None
                entry.update({
                    'interface': 'SATA / ATA',
                    'smart_available': str(ata.get('SmartSupported', '')).casefold() == 'true',
                    'smart_failing': failing,
                    'temperature_c': temp_c,
                    'power_on_hours': round(pos / 3600) if pos and pos > 0 else None,
                    'bad_sectors': bad_sec if bad_sec is not None and bad_sec >= 0 else None,
                    'unavailable_privileged_fields': ['ham SMART öznitelik tablosu (smartctl -a)'],
                    'uncertainty': 'Ayrıntılı ham SMART öznitelik tablosu için root yetkili smartctl gerekir.',
                })
            else:
                entry.update({
                    'interface': drv.get('ConnectionBus', 'bilinmiyor'),
                    'smart_available': False,
                    'uncertainty': 'Bu sürücü için UDisks2 SMART verisi mevcut değil.',
                })
            drives.append(entry)

    drives += read_emmc_health()

    # Enrich with sysfs NVMe hwmon temperature if missing
    nvme_temps: list[float] = []
    for tpath in sorted(Path('/sys/class/nvme').glob('nvme*/hwmon*/temp1_input')):
        try:
            v = int(tpath.read_text().strip()) / 1000.0
            if -20 <= v <= 130:
                nvme_temps.append(round(v, 1))
        except (OSError, ValueError):
            pass
    for idx, d in enumerate(drives):
        if d.get('interface') == 'NVMe' and d.get('temperature_c') is None and idx < len(nvme_temps):
            d['temperature_c'] = nvme_temps[idx]

    return {
        'available': bool(drives),
        'drives': drives,
        'smartctl_installed': bool(shutil.which('smartctl', path='/usr/bin:/usr/sbin')),
        'nvme_cli_installed': Path('/usr/bin/nvme').is_file(),
        'udisksctl_available': ok_ud,
        'collected_at': collected_at,
        'privacy_note': 'Disk seri numaraları ve WWN/NQN kimlikleri gizlilik gereği okunmadı.',
    }


def detect_environment(partitions=None, exists=None):
    """Dynamically detect root/boot filesystems, bootloader, and snapshot tool without hardcoding any distro."""
    path_exists = exists or (lambda p: Path(p).exists())
    if partitions is None:
        try:
            partitions = psutil.disk_partitions(all=True)
        except OSError:
            partitions = []
    by_mount = {getattr(m, 'mountpoint', ''): getattr(m, 'fstype', '') for m in partitions}
    root_fs = by_mount.get('/') or 'Doğrulanamadı'
    if root_fs in ('tmpfs', 'ramfs'):
        root_fs = by_mount.get('/usr') or root_fs  # the root is in memory; this is the disk the system is read from
    boot_fs = by_mount.get('/boot') or by_mount.get('/boot/efi') or by_mount.get('/efi') or 'Doğrulanamadı'
    if any(path_exists(p) for p in (
        '/boot/limine.conf', '/boot/limine/limine.conf', '/boot/EFI/limine/limine.conf',
        '/efi/limine.conf', '/efi/EFI/limine/limine.conf', '/etc/limine.conf',
    )) or (
        path_exists('/usr/bin/limine')
        and any(path_exists(p) for p in ('/etc/default/limine', '/etc/limine-entry-tool.conf', '/etc/limine-snapper-sync.conf'))
    ):
        bootloader = 'Limine'
    elif any(path_exists(p) for p in ('/boot/loader/loader.conf', '/efi/loader/loader.conf', '/boot/EFI/systemd/systemd-bootx64.efi')):
        bootloader = 'systemd-boot'
    elif any(path_exists(p) for p in ('/boot/grub/grub.cfg', '/boot/grub2/grub.cfg')) or (
        path_exists('/etc/default/grub') and any(path_exists(p) for p in ('/usr/bin/grub-mkconfig', '/usr/sbin/grub-mkconfig', '/usr/sbin/grub2-mkconfig'))
    ):
        bootloader = 'GRUB'
    else:
        bootloader = 'Doğrulanamadı'
    if path_exists('/usr/bin/snapper') and path_exists('/etc/snapper/configs'):
        snapshot_tool = 'Snapper'
    elif path_exists('/usr/bin/timeshift'):
        snapshot_tool = 'Timeshift'
    else:
        snapshot_tool = 'Doğrulanamadı'
    return {
        'rootFilesystem': root_fs,
        'bootFilesystem': boot_fs,
        'bootMount': next((p for p in ('/boot', '/boot/efi', '/efi') if by_mount.get(p)), ''),
        'bootloader': bootloader,
        'snapshotTool': snapshot_tool,
    }


def software_info(release=None, which=shutil.which, partitions=None, exists=None):
    release = platform.freedesktop_os_release() if release is None else release
    distro = release.get('ID', '')
    family = {distro, *release.get('ID_LIKE', '').split()}
    candidates = [('arch', 'pacman'), ('debian', 'apt'), ('fedora', 'dnf')]
    manager = next((binary for base, binary in candidates if base in family and which(binary)), '')
    env = detect_environment(partitions=partitions, exists=exists)
    return {'pythonVersion':platform.python_version(), 'qtVersion':qVersion(), 'distribution': release.get('PRETTY_NAME', 'Bilinmiyor'), 'id': distro,
            'kernel': platform.release(), 'desktop': os.environ.get('XDG_CURRENT_DESKTOP', 'Bilinmiyor'),
            'desktopVersion': os.environ.get('KDE_SESSION_VERSION', 'Bilinmiyor'),
            'session': os.environ.get('XDG_SESSION_TYPE', 'Bilinmiyor'),
            'architecture': platform.machine(), 'packageManager': manager or 'Doğrulanamadı',
            **env}


def research_environment(metrics, *, hardware=False):
    """Allowlisted local configuration for technical prompts, never a search query."""
    from .memory_store import credential
    software = metrics.get('inventory', {}).get('software', {})
    if not software:
        try:
            software = software_info()
        except OSError:
            software = {}
    fields = {key: software.get(key) for key in (
        'distribution', 'id', 'kernel', 'desktop', 'session', 'architecture', 'packageManager')}
    if hardware:
        fields.update(cpu=metrics.get('cpuName'), gpu=(metrics.get('gpu') or {}).get('name'))
        if isinstance(metrics.get('ramTotal'), int) and metrics['ramTotal']>0:
            fields['ramGiB'] = str(round(metrics['ramTotal']/2**30, 1))
    return {key: value[:120] for key, value in fields.items()
            if isinstance(value, str) and value.isprintable() and not credential(value)
            and value not in ('', 'Bilinmiyor', 'Doğrulanamadı', 'Ölçülemiyor')}


def update_suggestion(info):
    commands = {'pacman': 'sudo pacman -Syu', 'apt': 'sudo apt update && sudo apt upgrade',
                'dnf': 'sudo dnf upgrade --refresh'}
    command = commands.get(info.get('packageManager'))
    return ('Doğrulanan paket yöneticisi: ' + info['packageManager'] + '\nYalnızca öneri; sistem değiştirir, çalıştırılmadı:\n```sh\n' + command + '\n```' if command else
            'Dağıtım ile paket yöneticisi eşleştirilemedi; güncelleme komutu önerilmiyor.')


def plasma_version():
    value='Ölçülemiyor'
    binary = Path('/usr/bin/plasmashell')
    if binary.is_file():
        try:
            result=subprocess.run([str(binary),'--version'],capture_output=True,text=True,timeout=2)
            if result.returncode == 0: value = result.stdout.strip()[:100] or 'Ölçülemiyor'
        except (OSError,subprocess.TimeoutExpired): pass
    return value


def inventory():
    try:
        software = software_info()
    except OSError:
        software = {'distribution': 'Bilinmiyor', 'packageManager': 'Doğrulanamadı'}
    dmi = read_dmi_identity()
    hardware = {'Çekirdek / iş parçacığı': f'{psutil.cpu_count(logical=False) or "Bilinmiyor"} / {psutil.cpu_count() or "Bilinmiyor"}',
                'Bilgisayar': dmi['system_product']['display'],
                'Anakart': dmi['motherboard']['display'],
                'BIOS': dmi['bios']['display']}
    disks = []
    for disk in Path('/sys/block').glob('*'):
        if disk.name.startswith(('loop', 'ram', 'zram', 'dm-')) or _EMMC_SERVICE_AREA.fullmatch(disk.name): continue
        size = read_text(disk/'size')
        disks.append(f'{disk.name}: {int(size)*512/1073741824:.1f} GiB' if size.isdigit() else disk.name + ': Kapasite bilinmiyor')
    hardware['Depolama'] = '; '.join(disks) or 'Bilinmiyor'
    software['plasmaVersion']=plasma_version()
    runtime=Path(os.environ.get('XDG_RUNTIME_DIR','/nonexistent'))
    software['services'] = 'PipeWire soketi: ' + ('mevcut' if (runtime/'pipewire-0').is_socket() else 'bulunamadı') + ''
    return {'hardware': hardware, 'software': software, 'suggestion': update_suggestion(software), 'disks':disk_inventory()}


def gpu_name(device):
    """Use local PCI database via lspci and reconcile ambiguous multi-SKU names via Vulkan/OpenGL when available."""
    binary = shutil.which('lspci')
    bdf = device.resolve().name
    lspci_name = ''
    if binary and ':' in bdf:
        try:
            result = subprocess.run([binary, '-s', bdf], capture_output=True, text=True, timeout=2)
            if result.returncode == 0 and ': ' in result.stdout:
                lspci_name = result.stdout.strip().split(': ', 1)[1][:180]
        except (OSError, subprocess.TimeoutExpired):
            pass
    vendor = read_text(device / 'vendor', '').lower()
    dev_id = read_text(device / 'device', '').lower()
    if lspci_name and ' / ' in lspci_name:
        try:
            renderers = _collect_gpu_renderer_identities()
        except Exception:
            renderers = []
        matched = None
        for r in renderers:
            r_v = str(r.get('vendor_id') or '').lower()
            r_d = str(r.get('device_id') or '').lower()
            if vendor and dev_id and r_v == vendor and r_d == dev_id:
                matched = r
                break
        if matched is None and len(renderers) == 1:
            matched = renderers[0]
        if matched and matched.get('exact_model'):
            return f"{matched['exact_model']} ({lspci_name})"[:180]
    if lspci_name:
        return lspci_name
    return 'PCI ' + (vendor or '?') + ':' + (dev_id or '?')


def disk_type(device,sysclass=Path('/sys/class/block'),_seen=None):
    name=Path(device).resolve().name
    seen=set() if _seen is None else set(_seen)
    if name in seen or len(seen)>=8:return 'Türü ölçülemiyor'
    seen.add(name);node=sysclass/name
    if (node/'partition').exists():node=node.resolve().parent;name=node.name
    slaves=list((node/'slaves').glob('*'))[:16]
    if slaves:
        kinds=set(disk_type('/dev/'+s.name,sysclass,seen) for s in slaves)
        return ' / '.join(sorted(kinds))
    if name.startswith('mmcblk'):
        return {'MMC':'eMMC','SD':'SD kart'}.get(read_text(node/'device/type','').upper(),'eMMC / SD kart')
    rotational=read_text(node/'queue/rotational','')
    if rotational=='1':return 'HDD'
    if rotational!='0':return 'Türü ölçülemiyor'
    if name.startswith('nvme'):return 'NVMe SSD'
    # SCSI names also cover USB/SAS. Only sysfs ATA ancestry proves SATA.
    if any(part.startswith('ata') and part[3:].isdigit() for part in node.resolve().parts):return 'SATA SSD'
    return 'SSD (bağlantı türü ölçülemiyor)'


def disk_model(device,sysclass=Path('/sys/class/block'),_seen=None):
    name=Path(device).resolve().name
    seen=set() if _seen is None else set(_seen)
    if name in seen or len(seen)>=8:return 'Ölçülemiyor'
    seen.add(name);node=sysclass/name
    if (node/'partition').exists():node=node.resolve().parent;name=node.name
    slaves=list((node/'slaves').glob('*'))[:16]
    if slaves:
        models=[m for m in sorted({disk_model('/dev/'+s.name,sysclass,seen) for s in slaves}) if m and m!='Ölçülemiyor']
        return ' / '.join(models) or 'Ölçülemiyor'
    model=read_text(node/'device/model','') or (read_text(node/'device/name','') if name.startswith('mmcblk') else '')
    return model or 'Ölçülemiyor'

def disk_inventory(sysblock=Path('/sys/block')):
    result=[]
    root=system_root()
    mounts=sorted(psutil.disk_partitions(all=False),key=lambda m:(m.mountpoint!='/' ,len(m.mountpoint),m.mountpoint))
    for disk in sorted(sysblock.glob('*')):
        if disk.name.startswith(('loop','ram','zram','dm-')) or _EMMC_SERVICE_AREA.fullmatch(disk.name): continue
        size=read_text(disk/'size')
        usage=[]
        partitions=[]
        seen_filesystems=set()
        for mount in mounts:
            if re.fullmatch(re.escape(disk.name)+r'(?:p?\d+)?', Path(mount.device).name):
                identity=(mount.device,mount.fstype)
                if identity in seen_filesystems: continue
                try:
                    stats=psutil.disk_usage(mount.mountpoint)
                    seen_filesystems.add(identity)
                    used_gib=round(stats.used/1073741824,1)
                    total_gib=round(stats.total/1073741824,1)
                    free_bytes=getattr(stats,'free',max(0,stats.total-stats.used))
                    free_gib=round(free_bytes/1073741824,1)
                    usage.append(f'{mount.mountpoint}: {used_gib:.1f} / {total_gib:.1f} GiB (%{stats.percent:.0f})')
                    partitions.append({
                        # "/" is in memory here: name the partition by what it is, not by whichever folder of it is mounted first
                        'mountpoint': 'Sistem bölümü' if root != '/' and os.stat(mount.mountpoint).st_dev == os.stat(root).st_dev else mount.mountpoint,
                        'device': mount.device,
                        'fstype': mount.fstype or 'Bilinmiyor',
                        'usedGiB': used_gib,
                        'totalGiB': total_gib,
                        'freeGiB': free_gib,
                        'percent': round(float(stats.percent), 1),
                    })
                except OSError: pass
        result.append({'name':disk.name,'model':disk_model('/dev/'+disk.name,sysblock),
                       'type':disk_type('/dev/'+disk.name,sysblock),
                       'total':int(size)*512 if size.isdigit() else None,
                       'partitions':partitions,
                       'usage':'\n'.join(usage) or 'Bölüm kullanımına erişilemiyor'})
    return result
