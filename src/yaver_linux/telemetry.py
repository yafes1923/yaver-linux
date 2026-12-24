"""Read real, bounded OS counters; missing readings remain None."""

from datetime import datetime
import time
from pathlib import Path
import math
import os
import platform
import psutil
from .time_format import TURKEY_TZ


def read_number(path: Path) -> float | None:
    try:
        value = float(path.read_text().strip())
        return value if math.isfinite(value) else None
    except (OSError, ValueError):
        return None


def read_text(path: Path, default: str = "") -> str:
    try:
        return path.read_text().strip()[:120]
    except OSError:
        return default



def system_root(mounts: Path = Path("/proc/self/mounts")) -> str:
    """Where the system disk can be measured. "/" may live in memory (live media, stateless roots, a sandbox); /usr is then on the disk."""
    kinds = {}
    for line in read_text(mounts, "").splitlines():
        parts = line.split()
        if len(parts) > 2:
            kinds[parts[1]] = parts[2]
    return "/usr" if kinds.get("/") in ("tmpfs", "ramfs", "rootfs") and kinds.get("/usr") not in (None, "tmpfs", "ramfs") else "/"


def shared_gpu_power_gap(sysroot: Path = Path("/sys")) -> str:
    """Why an integrated GPU shows no watts: Intel counts them (RAPL "uncore"), but the kernel lets only root read the counter."""
    for zone in (sysroot / "class/powercap").glob("intel-rapl:*"):
        if read_text(zone / "name", "") == "uncore" and not os.access(zone / "energy_uj", os.R_OK):
            return "Sayaç yalnız yöneticiye açık"
    return "Sürücü bu değeri vermiyor"


class TelemetryReader:
    def __init__(self, sysroot: Path = Path("/sys")):
        self.sysroot = sysroot
        self.primed = False
        self.gpu_names = {}
        # amdgpu's gpu_busy_percent is instantaneous; reads between samples are averaged so the
        # reported value covers the whole sampling interval, like CPU %.
        self._gpu_busy_path: Path | None = None
        self._gpu_busy_sum = 0.0
        self._gpu_busy_count = 0
        self._intel_sleep: tuple[Path, float, dict[str, float]] | None = None
        self.cpu_name = platform.machine()
        try:
            for line in Path("/proc/cpuinfo").read_text().splitlines():
                if line.startswith("model name"):
                    self.cpu_name = line.split(":", 1)[1].strip()
                    break
        except OSError:
            pass

    def sensors(self) -> tuple[list[dict], list[dict]]:
        from . import _native
        if _native.is_available():
            native_res = _native.read_hwmon_sensors(str(self.sysroot))
            if native_res is not None:
                return native_res
        temperatures, fans = [], []
        hwmon_root = self.sysroot / "class/hwmon"
        if not hwmon_root.exists():
            return temperatures, fans
        try:
            hw_dirs = sorted(hwmon_root.glob("hwmon*"))
        except OSError:
            return temperatures, fans
        for hw in hw_dirs:
            name = read_text(hw / "name", hw.name)
            try:
                device = str((hw / 'device').resolve())
            except OSError:
                device = ''
            try:
                temp_paths = sorted(hw.glob("temp*_input"))
                fan_paths = sorted(hw.glob("fan*_input"))
            except OSError:
                continue
            for path in temp_paths:
                value = read_number(path)
                if value is None or not -30 <= value / 1000 <= 150:
                    continue
                stem = path.name.removesuffix("_input")
                label = read_text(hw / (stem + "_label"), stem)
                item = {"name": name, "label": label, "value": round(value / 1000, 1), "source": str(path), 'device': device}
                # Device-reported limits, only when plausible (e.g. NVMe "Sensor 2" reports 65261 °C = unset).
                for limit in ("max", "crit"):
                    raw_limit = read_number(hw / f"{stem}_{limit}")
                    item[limit] = round(raw_limit / 1000, 1) if raw_limit is not None and 20 <= raw_limit / 1000 <= 150 else None
                if name == "nvme" and label != "Composite":
                    # NVMe "Temperature Sensor N" values are vendor-defined (spec does not say what they
                    # measure). Owner's KINGSTON SNV3S1000G: Sensor 2 stayed at 70.85 °C during a 6 GB
                    # write while Composite rose 35.9 -> 37.9 °C (2026-12-05). Never alarm on these.
                    item["vendorDefined"] = True
                    item["note"] = ("Üretici tanımlı ek NVMe sensörü; neyi ölçtüğü belgelenmemiştir. "
                                    "Sıcaklık uyarıları yalnız Composite değerine ve cihazın bildirdiği eşiklere göre verilir."
                                    + ("" if item["max"] is not None else " Cihaz bu sensör için geçerli bir eşik bildirmiyor."))
                temperatures.append(item)
            for path in fan_paths:
                value = read_number(path)
                valid = value is not None and 0 < value <= 30000
                fans.append({'name': name, 'label': path.stem, 'value': int(value) if valid else None,
                             'rawValue': value, 'source': str(path), 'device': device,
                             'status': 'Ölçüldü' if valid else 'Ölçülemiyor; sıfır değer fanın durduğunu doğrulamaz'})
        return temperatures, fans

    def read_cpu_freq(self) -> tuple[float | None, float | None]:
        """Safely read current and max CPU frequency in MHz without raising."""
        try:
            freq = psutil.cpu_freq()
        except (OSError, RuntimeError, AttributeError):
            return None, None
        if not freq:
            return None, None
        cur = getattr(freq, 'current', None)
        mx = getattr(freq, 'max', None)
        cur_mhz = round(cur, 0) if isinstance(cur, (int, float)) and math.isfinite(cur) and cur > 0 else None
        max_mhz = round(mx, 0) if isinstance(mx, (int, float)) and math.isfinite(mx) and mx > 0 else None
        return cur_mhz, max_mhz

    def read_cpu_temp(self, temperatures: list[dict] | None = None) -> float | None:
        """Read CPU temperature strictly from known CPU hwmon sensors; never fabricates values."""
        if temperatures is None:
            temperatures = []
            hwmon_root = self.sysroot / "class/hwmon"
            if hwmon_root.exists():
                try:
                    hw_dirs = sorted(hwmon_root.glob("hwmon*"))
                except OSError:
                    hw_dirs = []
                for hw in hw_dirs:
                    name = read_text(hw / "name", hw.name)
                    if name not in {"k10temp", "coretemp", "zenpower", "x86_pkg_temp", "cpu_thermal"}:
                        continue
                    try:
                        temp_paths = sorted(hw.glob("temp*_input"))
                    except OSError:
                        continue
                    for path in temp_paths:
                        value = read_number(path)
                        if value is None or not -30 <= value / 1000 <= 150:
                            continue
                        stem = path.name.removesuffix("_input")
                        label = read_text(hw / (stem + "_label"), stem)
                        temperatures.append({"name": name, "label": label, "value": round(value / 1000, 1)})
        primary = (
            ("k10temp", "Tctl"),
            ("coretemp", "Package id 0"),
            ("zenpower", "Tctl"),
        )
        secondary = (
            ("k10temp", "Tdie"),
            ("zenpower", "Tdie"),
            ("k10temp", "temp1"),
            ("coretemp", "Core 0"),
            ("coretemp", "temp1"),
            ("x86_pkg_temp", "temp1"),
            ("cpu_thermal", "temp1"),
        )
        for driver, label in primary + secondary:
            for item in temperatures:
                if item.get("name") == driver and item.get("label") == label:
                    return item["value"]
        from .system_info import cpu_zone_temp
        return cpu_zone_temp(self.sysroot / "class/thermal")

    @staticmethod
    def _valid_busy(value: float | None) -> bool:
        return value is not None and value.is_integer() and 0 <= value <= 100

    def poll_gpu_busy(self) -> None:
        """One cheap sysfs read between samples (the worker calls this a few times per interval)."""
        if self._gpu_busy_path is None:
            return
        value = read_number(self._gpu_busy_path)
        if self._valid_busy(value):
            self._gpu_busy_sum += value
            self._gpu_busy_count += 1

    def gpu(self) -> dict:
        for card in sorted((self.sysroot / "class/drm").glob("card[0-9]*")):
            if "-" in card.name:
                continue
            device = card / "device"
            busy = read_number(device / "gpu_busy_percent")
            total = read_number(device / "mem_info_vram_total")
            if busy is None and total is None:
                continue
            used = read_number(device / "mem_info_vram_used")
            if str(device) not in self.gpu_names:
                from .system_info import gpu_name
                self.gpu_names[str(device)] = gpu_name(device)
            busy_path = device / "gpu_busy_percent"
            if self._gpu_busy_path != busy_path:
                self._gpu_busy_path, self._gpu_busy_sum, self._gpu_busy_count = busy_path, 0.0, 0
            total_busy, count = self._gpu_busy_sum, self._gpu_busy_count
            if self._valid_busy(busy):
                total_busy, count = total_busy + busy, count + 1
            self._gpu_busy_sum, self._gpu_busy_count = 0.0, 0
            usage = round(total_busy / count, 1) if count and self._valid_busy(busy) else None
            return {"name": self.gpu_names[str(device)],
                    "usage": usage, "usageSamples": count if usage is not None else 0,
                    "usageSource": str(busy_path), "rawUsage": busy,
                    "vramTotal": total, "vramUsed": used, "source": str(device)}
        return self._intel_gpu() or {
            "name": "GPU", "usage": None, "vramTotal": None, "vramUsed": None, "source": "Desteklenen sysfs sayacı yok"}

    def _intel_gpu(self) -> dict | None:
        """i915 has no busy counter for unprivileged readers, but it counts the time the GPU slept (RC6).

        The awake share is an upper bound of the load, so the card names it "etkin süre" instead of usage."""
        for card in sorted((self.sysroot / "class/drm").glob("card[0-9]*")):
            if "-" in card.name or "DRIVER=i915" not in read_text(card / "device/uevent", ""):
                continue
            device = card / "device"
            asleep = {c.parent.name: v for c in card.glob("gt/gt[0-9]*/rc6_residency_ms")
                      if (v := read_number(c)) is not None and read_number(c.parent / "rc6_enable") != 0}
            now, last = time.monotonic(), self._intel_sleep
            self._intel_sleep = (card, now, asleep) if asleep else None
            usage = None
            if asleep and last and last[0] == card and now - last[1] >= .2:
                span = (now - last[1]) * 1000
                shares = [(v - last[2][gt]) / span for gt, v in asleep.items() if v >= last[2].get(gt, float("inf"))]
                if shares:  # the busiest engine group decides
                    usage = round(100 * min(1.0, max(0.0, 1 - min(shares))), 1)
            if str(device) not in self.gpu_names:
                from .system_info import gpu_name
                self.gpu_names[str(device)] = gpu_name(device)
            clock = read_number(card / "gt_act_freq_mhz")
            return {"name": self.gpu_names[str(device)], "usage": usage, "usageKind": "awake", "integrated": True,
                    "usageSource": str(card / "gt/gt0/rc6_residency_ms"), "activeClockMhz": clock if clock else None,
                    "powerGap": shared_gpu_power_gap(self.sysroot),
                    "vramTotal": None, "vramUsed": None, "source": str(device)}
        return None

    def _hwmon_extra(self, gpu_device: str) -> tuple[dict, dict]:
        """Read optional GPU clocks/power/mem-temp and NVMe temperatures from hwmon safely."""
        gpu_extra = {
            'coreClockMhz': None,
            'memClockMhz': None,
            'powerWatts': None,
            'powerCapWatts': None,
            'memTemp': None,
        }
        disk_temps = {}
        for hw in sorted((self.sysroot / 'class/hwmon').glob('hwmon*')):
            name = read_text(hw / 'name', hw.name)
            try:
                device = str((hw / 'device').resolve())
            except OSError:
                device = ''
            if name == 'amdgpu' and (not gpu_device or device == gpu_device):
                f1 = read_number(hw / 'freq1_input')
                f2 = read_number(hw / 'freq2_input')
                p_avg = read_number(hw / 'power1_average')
                if p_avg is None:
                    p_avg = read_number(hw / 'power1_input')
                p_cap = read_number(hw / 'power1_cap')
                if f1 is not None and f1 > 0:
                    gpu_extra['coreClockMhz'] = round(f1 / 1_000_000, 0)
                if f2 is not None and f2 > 0:
                    gpu_extra['memClockMhz'] = round(f2 / 1_000_000, 0)
                if p_avg is not None and 0 <= p_avg / 1_000_000 <= 1200:
                    gpu_extra['powerWatts'] = round(p_avg / 1_000_000, 1)
                if p_cap is not None and 0 < p_cap / 1_000_000 <= 1200:
                    gpu_extra['powerCapWatts'] = round(p_cap / 1_000_000, 1)
            elif name == 'nvme':
                t_val = read_number(hw / 'temp1_input')
                if t_val is not None and -30 <= t_val / 1000 <= 150:
                    ctrl = Path(device).name if device else ''
                    if ctrl:
                        disk_temps[ctrl] = round(t_val / 1000, 1)
        return gpu_extra, disk_temps

    def sample(self) -> dict:
        try:
            cpu = psutil.cpu_percent(interval=None)
        except (OSError, RuntimeError):
            cpu = None
        cpu = cpu if self.primed else None
        self.primed = True
        cpu_freq_mhz, cpu_freq_max_mhz = self.read_cpu_freq()
        memory = psutil.virtual_memory()
        ram_cached = int(getattr(memory, 'cached', 0) or 0) + int(getattr(memory, 'buffers', 0) or 0)
        try:
            swap = psutil.swap_memory()
            swap_total, swap_used, swap_percent = swap.total, swap.used, swap.percent
        except OSError:
            swap_total, swap_used, swap_percent = 0, 0, None
        disk = psutil.disk_usage(system_root())
        temps, fans = self.sensors()
        cpu_temp = self.read_cpu_temp(temps)
        gpu = self.gpu()
        gpu_device = ''
        if gpu.get('usage') is not None or gpu.get('vramTotal') is not None:
            try:
                gpu_device = str(Path(gpu['source']).resolve())
            except OSError:
                gpu_device = ''
        gpu_temp = next((x["value"] for x in temps if x["name"] == "amdgpu" and x["label"] == "edge" and (not gpu_device or x["device"] == gpu_device)), None)
        gpu_mem_temp = next((x["value"] for x in temps if x["name"] == "amdgpu" and x["label"] == "mem" and (not gpu_device or x["device"] == gpu_device)), None)
        gpu_extra, disk_temps = self._hwmon_extra(gpu_device)
        gpu_extra['memTemp'] = gpu_mem_temp
        if gpu.get('activeClockMhz'):
            gpu_extra['coreClockMhz'] = gpu['activeClockMhz']
        vram_total = gpu.get('vramTotal')
        vram_used = gpu.get('vramUsed')
        vram_pct = round(vram_used / vram_total * 100, 1) if (isinstance(vram_total, (int, float)) and vram_total > 0 and isinstance(vram_used, (int, float)) and vram_used >= 0) else None
        gpu = {**gpu, **gpu_extra, 'vramPercent': vram_pct}
        friendly = friendly_sensors(temps, gpu_device)
        all_temps = all_temperature_sensors(temps, gpu_device)
        gpu_fans = [x for x in fans if x['name'] == 'amdgpu' and (not gpu_device or x['device'] == gpu_device)]
        if not gpu_fans:
            gpu_fans = [{'name': 'Ekran kartı fanı', 'value': None, 'source': '', 'rawValue': None,
                         'status': 'Ölçülemiyor; desteklenen GPU fan sayacı yok'}]
        for fan in gpu_fans:
            fan['title'] = 'Ekran kartı fanı'
        return {"cpu": cpu, "cpuName": self.cpu_name, "cpuTemp": cpu_temp,
                "cpuFreqMhz": cpu_freq_mhz, "cpuFreqMaxMhz": cpu_freq_max_mhz,
                "ram": memory.percent, "ramAvailable": memory.available, "ramUsed": memory.total - memory.available,
                "ramTotal": memory.total, "ramCached": ram_cached,
                "swapTotal": swap_total, "swapUsed": swap_used, "swapPercent": swap_percent,
                "disk": disk.percent, "diskUsed": disk.used, "diskTotal": disk.total,
                "diskTemperatures": disk_temps,
                "gpu": gpu, "gpuTemp": gpu_temp, "temperatures": temps, "fans": fans,
                'friendlyTemperatures': friendly, 'allTemperatures': all_temps, 'gpuFans': gpu_fans,
                "timestamp": datetime.now(TURKEY_TZ).strftime("%H:%M:%S"), "available": True}


def friendly_sensors(temperatures, gpu_device=''):
    """Only core driver/label combinations with known meaning get a compact friendly title."""
    titles = {('k10temp', 'Tctl'): 'İşlemci sıcaklığı', ('coretemp', 'Package id 0'): 'İşlemci sıcaklığı',
              ('amdgpu', 'edge'): 'Ekran kartı sıcaklığı', ('amdgpu', 'mem'): 'Ekran kartı bellek sıcaklığı',
              ('nvme', 'Composite'): 'SSD sıcaklığı'}
    result, seen = [], set()
    for sensor in temperatures:
        key = sensor['name'], sensor['label']
        title = titles.get(key)
        if not title or (sensor['name'] == 'amdgpu' and gpu_device and sensor.get('device') != gpu_device):
            continue
        identity = (sensor.get('device', sensor['source']), title)
        if identity not in seen:
            result.append({**sensor, 'title': title})
            seen.add(identity)
    return result


def all_temperature_sensors(temperatures, gpu_device=''):
    """Map all relevant real hwmon temperature sensors to accurate Turkish labels without fabricating readings."""
    exact_titles = {
        ('k10temp', 'Tctl'): 'İşlemci sıcaklığı (Tctl)',
        ('k10temp', 'Tdie'): 'İşlemci çekirdek sıcaklığı (Tdie)',
        ('zenpower', 'Tctl'): 'İşlemci sıcaklığı (Tctl)',
        ('zenpower', 'Tdie'): 'İşlemci çekirdek sıcaklığı (Tdie)',
        ('coretemp', 'Package id 0'): 'İşlemci sıcaklığı (Paket)',
        ('x86_pkg_temp', 'temp1'): 'İşlemci paket sıcaklığı',
        ('cpu_thermal', 'temp1'): 'İşlemci sıcaklığı',
        ('amdgpu', 'edge'): 'Ekran kartı sıcaklığı (edge)',
        ('amdgpu', 'junction'): 'Ekran kartı bağlantı noktası sıcaklığı (hotspot)',
        ('amdgpu', 'mem'): 'Ekran kartı bellek sıcaklığı (VRAM)',
        ('nvme', 'Composite'): 'NVMe SSD sıcaklığı (Composite)',
        ('acpitz', 'temp1'): 'Sistem ACPI sıcaklığı',
    }
    result, seen = [], set()
    for sensor in temperatures:
        drv = str(sensor.get('name') or '').strip()
        lbl = str(sensor.get('label') or '').strip()
        if drv == 'amdgpu' and gpu_device and sensor.get('device') != gpu_device:
            continue
        title = exact_titles.get((drv, lbl))
        if not title:
            if drv in ('k10temp', 'zenpower') and lbl.startswith('Tccd'):
                title = f'İşlemci yonga sıcaklığı ({lbl})'
            elif drv == 'coretemp' and lbl.startswith('Core '):
                title = f'İşlemci çekirdek sıcaklığı ({lbl})'
            elif drv == 'nvme' and lbl.startswith('Sensor '):
                title = f'NVMe ek sensör ({lbl}, üretici tanımlı)'
            elif drv in ('spd5118', 'jc42', 'ddr5'):
                title = f'RAM modül sıcaklığı ({drv}/{lbl})'
            elif 'xhci' in drv or drv in ('prom21_xhci', 'pch_cannonlake', 'pch_cometlake', 'pch_alderlake'):
                title = f'Anakart yonga seti sıcaklığı ({drv})'
            elif drv in ('nct6775', 'nct6798', 'it87', 'asus_ec_sensors', 'gigabyte_wmi', 'k10temp', 'nouveau'):
                title = f'Donanım sensörü ({drv}/{lbl})'
        if not title:
            continue
        identity = (sensor.get('device', sensor.get('source', '')), drv, lbl)
        if identity not in seen:
            result.append({**sensor, 'title': title})
            seen.add(identity)
    return result
