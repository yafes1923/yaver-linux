"""Allowlisted support report with no chats, model paths or credentials."""
import json
import os
import platform
import re
from pathlib import Path
from . import __version__
from .time_format import TURKEY_TZ


from .sensitive_text import mask_secrets

_UFW_MAC_RE = re.compile(r'(?i)\b(MAC=)[0-9a-f]{2}(?::[0-9a-f]{2}){5,13}\b')
_STD_MAC_RE = re.compile(r'(?<![0-9A-Fa-f:-])(?:[0-9A-Fa-f]{2}[:-]){5}[0-9A-Fa-f]{2}(?![0-9A-Fa-f:-])')


def mask_mac_addresses(text):
    """Mask Ethernet/Wi-Fi/Bluetooth MAC addresses and UFW MAC= frame headers without touching timestamps or PCI IDs."""
    from . import _native
    if _native.is_available():
        native_res = _native.mask_mac_addresses(str(text or ''))
        if native_res is not None:
            return native_res
    s = _UFW_MAC_RE.sub(r'\1[MAC gizlendi]', str(text or ''))
    return _STD_MAC_RE.sub('[MAC gizlendi]', s)


def _read_os_pretty_name():
    try:
        for line in Path('/etc/os-release').read_text(encoding='utf-8', errors='replace').splitlines():
            if line.startswith('PRETTY_NAME='):
                return line.split('=', 1)[1].strip().strip('"').strip("'")
        for line in Path('/etc/os-release').read_text(encoding='utf-8', errors='replace').splitlines():
            if line.startswith('NAME='):
                return line.split('=', 1)[1].strip().strip('"').strip("'")
    except OSError:
        pass
    return platform.system() or 'Linux'


def export_environment_header_lines():
    """Return consistent environment metadata lines for technical clipboard exports."""
    distro = _read_os_pretty_name()
    kernel = platform.release() or '-'
    desktop = (os.environ.get('XDG_CURRENT_DESKTOP') or os.environ.get('DESKTOP_SESSION') or '').strip()
    session_type = (os.environ.get('XDG_SESSION_TYPE') or '').strip()
    qt_platform = ''
    try:
        from PySide6.QtGui import QGuiApplication
        app = QGuiApplication.instance()
        if isinstance(app, QGuiApplication):
            qt_platform = (app.platformName() or '').strip()
    except Exception:
        pass
    desktop_parts = [p for p in (desktop, session_type or qt_platform) if p]
    desktop_label = ' · '.join(dict.fromkeys(desktop_parts)) if desktop_parts else 'Bilinmiyor'
    return [
        f'Yaver sürümü: {__version__}',
        f'Dağıtım: {distro}',
        f'Çekirdek: {kernel}',
        f'Masaüstü ortamı: {desktop_label}',
    ]


def sanitize_technical_log(text):
    """Redact credentials/secrets/tokens/headers/MACs while preserving useful diagnostic identifiers (units, commands, exit codes)."""
    s = str(text or '')
    s = re.sub(r'\x1b\][^\x07]*(?:\x07|\x1b\\)', '', s)
    s = re.sub(r'\x1b\[[0-?]*[ -/]*[@-~]', '', s)
    s = mask_secrets(s)
    # Redact Bearer / Authorization / API keys / JWTs / key=value secrets
    s = re.sub(r'(?i)\b(authorization|x-api-key|proxy-authorization|cookie|set-cookie)\s*:\s*[^\r\n]+', r'\1: [gizlendi]', s)
    s = re.sub(r'(?i)(?:bearer\s+\S+|sk-[A-Za-z0-9_-]{8,}|AIza[0-9A-Za-z_-]{20,}|gh[pousr]_[A-Za-z0-9_]{16,}|eyJ[\w-]+\.[\w-]+\.[\w-]+)', '[gizlendi]', s)
    s = re.sub(
        r'''(?ix)(["']?\b(?:access_token|refresh_token|id_token|api[_-]?key|client_secret|auth_token|token|password|passwd|parola|secret|private_key)\b["']?\s*[:=]\s*)(?:"[^"]*"|'[^']*'|[^\s,;}]+)''',
        r'\1[gizlendi]',
        s,
    )
    # Redact real email addresses while preserving systemd templated units like user@1000.service
    s = re.sub(
        r'\b[\w.+-]+@(?!\d+\.(?:service|slice|scope|socket|target)\b)[\w.-]+\.[A-Za-z]{2,}\b',
        '[e-posta gizlendi]',
        s,
    )
    # Mask MAC addresses (both 6-octet MACs and UFW 14-octet MAC= frame headers)
    s = mask_mac_addresses(s)
    # Mask home username without destroying diagnostic context
    s = re.sub(r'/home/[^/\s"\',;]+', '/home/[kullanıcı]', s)
    return ''.join(c for c in s if c in '\n\t' or ord(c) >= 32)


def sanitize_export(text, *, private=False):
    """Keep plain text and Markdown structure while removing credentials."""
    value = str(text or "")
    value = re.sub(r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?-----END [A-Z0-9 ]*PRIVATE KEY-----",
                   "[özel anahtar gizlendi]", value, flags=re.S)
    value = re.sub(r"(https?://)[^/\s@\"',}]+@[^/\s\"',}]+", "[kimlik bilgili bağlantı gizlendi]", value, flags=re.I)
    value = re.sub(
        r"https?://[^\s)>\"',}]+[?&](?:key|token|access_token|signature|sig|x-amz-signature|api_key|code)=[^\s)>\"',}]+",
        "[imzalı bağlantı gizlendi]", value, flags=re.I,
    )
    result = sanitize_technical_log(value)
    return sanitize(result) if private else result


def sanitize(text):
    text = re.sub(r'\x1b\][^\x07]*(?:\x07|\x1b\\)', '', text)
    text = re.sub(r'\x1b\[[0-?]*[ -/]*[@-~]', '', text)
    text = re.sub(r'-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----.*?-----END [A-Z0-9 ]*PRIVATE KEY-----', '[özel anahtar gizlendi]', text, flags=re.S)
    text = mask_secrets(text)
    text = re.sub(r'https?://\S+', '[bağlantı gizlendi]', text)
    text = re.sub(
        r'(?i)(?:bearer\s+\S+|\bsk-[A-Za-z0-9_-]{12,}|\b(?:gh[pousr]|github_pat)_[A-Za-z0-9_]{16,}'
        r'|\bAIza[0-9A-Za-z_-]{20,}|\b(?:AKIA|ASIA)[0-9A-Z]{16}\b|\bxox[bpas]-[A-Za-z0-9-]{10,}'
        r'|eyJ[\w-]+\.[\w-]+\.[\w-]+)',
        '[gizlendi]',
        text,
    )
    text = re.sub(r'''(?ix)(?:["']?\b(?:access_token|refresh_token|api[_-]?key|token|password|parola|secret|authorization)["']?\s*[:=]\s*)(?:"[^"]*"|'[^']*'|[^\s,;}]+)''', '[gizli alan]', text)
    text = re.sub(r'(?<!\w)/(?:home|tmp|run/user|mnt|media)/[^\s"\n,;]+', '[özel yol]', text)
    text = re.sub(r'[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}', '[e-posta]', text)
    text = mask_mac_addresses(text)
    return ''.join(c for c in text if c in '\n\t' or ord(c) >= 32)


def _read_smaps_rollup_mib(pid):
    """Read lightweight Linux /proc/<pid>/smaps_rollup memory accounting in MiB."""
    path = Path(f'/proc/{int(pid)}/smaps_rollup')
    try:
        raw = path.read_text(encoding='utf-8', errors='replace')
    except OSError:
        return None
    vals = {}
    for line in raw.splitlines():
        if ':' not in line:
            continue
        key, rest = line.split(':', 1)
        toks = rest.strip().split()
        if toks and toks[0].isdigit():
            vals[key.strip()] = round(int(toks[0]) / 1024.0, 2)
    priv_clean = vals.get('Private_Clean', 0.0)
    priv_dirty = vals.get('Private_Dirty', 0.0)
    return {
        'rss_mib': vals.get('Rss', 0.0),
        'pss_mib': vals.get('Pss', 0.0),
        'pss_anon_mib': vals.get('Pss_Anon'),
        'pss_file_mib': vals.get('Pss_File'),
        'pss_shmem_mib': vals.get('Pss_Shmem'),
        'uss_mib': round(priv_clean + priv_dirty, 2),
        'private_dirty_mib': priv_dirty,
        'private_clean_mib': priv_clean,
        'shared_clean_mib': vals.get('Shared_Clean', 0.0),
        'swap_mib': vals.get('Swap', 0.0),
    }


def _worker_role_from_cmdline(pid):
    """Map child process cmdline to an allowlisted role tag; never log paths, prompts, or secrets."""
    try:
        raw = Path(f'/proc/{int(pid)}/cmdline').read_bytes()
    except OSError:
        return 'unknown'
    args = [part.decode('utf-8', 'replace') for part in raw.split(b'\x00') if part]
    executable = Path(args[0]).name if args else ''
    identities = {executable}
    if executable.startswith("python") and len(args) > 1:
        if args[1:2] == ["-m"] and len(args) > 2:
            identities.add(args[2])
        else:
            identities.add(Path(args[1]).name)
    if executable == "bwrap":
        identities.update(Path(arg).name for arg in args if arg in
                          ("/codex-bin/codex", "/codex-bin/codex-code-mode-host"))
    for token, role in (
        ('pocket_worker.py', 'pocket_tts'),
        ('yaver_linux.agent.playwright_worker', 'playwright_worker'),
        ('computer-use-linux', 'computer_use'),
        ('node', 'node_helper'),
        ('chrome-headless-shell', 'headless_browser'),
        ('yaver_linux.audio.device_worker', 'audio_device'),
        ('yaver_linux.audio.worker', 'audio_stt_tts'),
        ('yaver_linux.network.background_worker', 'background_research'),
        ('yaver_linux.network.image_worker', 'image_preview'),
        ('yaver_linux.network.worker', 'network_research'),
        ('yaver_linux.actions.package_worker', 'package_worker'),
        ('yaver_linux.actions.worker', 'action_worker'),
        ('yaver_linux.memory_worker', 'memory_worker'),
        ('yaver_linux.credentials_worker', 'credentials_worker'),
        ('codex', 'codex_provider'),
        ('agy', 'antigravity_provider'),
        ('xdg-dbus-proxy', 'credentials_worker'),
        ('gst-launch', 'screen_capture'),
    ):
        if token in identities:
            return role
    return 'child_other'


def _descendant_pids(root_pid):
    children = {}
    try:
        entries = list(Path('/proc').iterdir())
    except OSError:
        return []
    for entry in entries:
        if not entry.name.isdigit():
            continue
        pid = int(entry.name)
        try:
            stat = (entry / 'stat').read_text(encoding='utf-8', errors='replace')
            rp = stat.rfind(')')
            ppid = int(stat[rp + 2:].split()[1])
            children.setdefault(ppid, []).append(pid)
        except (OSError, ValueError, IndexError):
            continue
    out = []
    stack = list(children.get(int(root_pid), ()))
    while stack:
        p = stack.pop()
        out.append(p)
        stack.extend(children.get(p, ()))
    return sorted(out)


def _read_cgroup_memory_mib():
    try:
        lines = Path('/proc/self/cgroup').read_text(encoding='utf-8', errors='replace').strip().splitlines()
        if not lines:
            return {}
        rel = lines[-1].split('::', 1)[1] if '::' in lines[-1] else ''
        base = Path('/sys/fs/cgroup') / rel.lstrip('/')
        out = {}
        for fname, key in (('memory.current', 'current_mib'), ('memory.peak', 'peak_mib')):
            fp = base / fname
            if fp.is_file():
                val = fp.read_text(encoding='utf-8', errors='replace').strip()
                if val.isdigit():
                    out[key] = round(int(val) / (1024.0 * 1024.0), 2)
        return out
    except OSError:
        return {}


def sample_process_memory(pid=None):
    """Collect a low-overhead, privacy-safe memory snapshot of Yaver and its direct/descendant workers."""
    root = os.getpid() if pid is None else int(pid)
    main = _read_smaps_rollup_mib(root) or {
        'rss_mib': 0.0, 'pss_mib': 0.0, 'uss_mib': 0.0,
        'private_dirty_mib': 0.0, 'private_clean_mib': 0.0, 'shared_clean_mib': 0.0, 'swap_mib': 0.0,
    }
    tree_rss = main['rss_mib']
    tree_pss = main['pss_mib']
    tree_uss = main['uss_mib']
    tree_pd = main['private_dirty_mib']
    workers = []
    excluded = 0
    for kpid in _descendant_pids(root):
        role = _worker_role_from_cmdline(kpid)
        if role in ('unknown', 'child_other'):
            excluded += 1
            continue
        sm = _read_smaps_rollup_mib(kpid)
        if not sm:
            continue
        tree_rss += sm['rss_mib']
        tree_pss += sm['pss_mib']
        tree_uss += sm['uss_mib']
        tree_pd += sm['private_dirty_mib']
        workers.append({
            'role': role,
            'rss_mib': sm['rss_mib'],
            'pss_mib': sm['pss_mib'],
            'uss_mib': sm['uss_mib'],
            'private_dirty_mib': sm['private_dirty_mib'],
        })
    return {
        'main': main,
        'tree': {
            'rss_mib': round(tree_rss, 2),
            'pss_mib': round(tree_pss, 2),
            'uss_mib': round(tree_uss, 2),
            'private_dirty_mib': round(tree_pd, 2),
            'worker_count': len(workers),
            'unattributed_descendants': excluded,
        },
        'workers': workers[:16],
        'cgroup': _read_cgroup_memory_mib(),
    }


def trim_native_heap():
    """Run Python GC and ask glibc to return freed C++/Qt heap pages to the Linux kernel."""
    import gc
    gc.collect()
    if platform.system() != 'Linux':
        return False
    try:
        import ctypes
        libc = ctypes.CDLL('libc.so.6')
        fn = getattr(libc, 'malloc_trim', None)
        if fn is None:
            return False
        fn.argtypes = [ctypes.c_size_t]
        fn.restype = ctypes.c_int
        return bool(fn(0))
    except OSError:
        return False


class MemoryDiagnosticsMonitor:
    """Lightweight in-process memory health sampler with bounded rotated JSONL logs.

    Detects sustained idle growth or persistent high usage without triggering false alarms
    on brief legitimate spikes (active voice models, heavy research, package ops).
    Never terminates processes and never stores prompts, paths, or credentials.
    """
    MAX_ENTRIES = 120
    IDLE_MAIN_RSS_WARN_MIB = 650.0
    IDLE_TREE_RSS_WARN_MIB = 950.0
    SUSTAINED_BREACH_SAMPLES = 5
    MONOTONIC_SLOPE_SAMPLES = 5
    MONOTONIC_SLOPE_DELTA_MIB = 150.0

    def __init__(self, log_path, *, sampler=None, clock=None, persist_min_interval_s=0.0):
        self.path = Path(log_path)
        self._sampler = sampler or sample_process_memory
        self._clock = clock
        self._persist_min_interval_s = max(0.0, float(persist_min_interval_s or 0.0))
        self._last_persisted_mono = 0.0
        self._last_persisted_rss = None
        self._samples = []
        self._consecutive_idle_breach = 0
        self._anomaly_count = 0
        self._last_anomaly = ''
        self._last_snapshot = None

    def sample(self, workload='idle'):
        from datetime import datetime
        import time
        tag = str(workload or 'idle').strip()[:32]
        if tag not in ('idle', 'chat', 'agent_task', 'research', 'voice', 'screen_share', 'package_op', 'background_research'):
            tag = 'other'
        snap = self._sampler()
        now_iso = self._clock() if self._clock else datetime.now(TURKEY_TZ).isoformat(timespec='seconds')
        entry = {
            'time': now_iso,
            'workload': tag,
            'main_rss_mib': snap['main']['rss_mib'],
            'main_pss_mib': snap['main']['pss_mib'],
            'main_pss_anon_mib': snap['main'].get('pss_anon_mib'),
            'main_pss_file_mib': snap['main'].get('pss_file_mib'),
            'main_pss_shmem_mib': snap['main'].get('pss_shmem_mib'),
            'main_uss_mib': snap['main']['uss_mib'],
            'main_private_dirty_mib': snap['main']['private_dirty_mib'],
            'tree_rss_mib': snap['tree']['rss_mib'],
            'tree_pss_mib': snap['tree']['pss_mib'],
            'tree_uss_mib': snap['tree']['uss_mib'],
            'worker_count': snap['tree']['worker_count'],
            'workers': snap.get('workers', []),
            'cgroup_current_mib': (snap.get('cgroup') or {}).get('current_mib'),
            'cgroup_peak_mib': (snap.get('cgroup') or {}).get('peak_mib'),
            'anomaly': '',
        }
        anomaly = self._evaluate_anomaly(entry)
        entry['anomaly'] = anomaly
        if anomaly:
            self._anomaly_count += 1
            self._last_anomaly = anomaly
        self._last_snapshot = entry
        self._samples.append(entry)
        if len(self._samples) > 30:
            del self._samples[:-30]
        now_mono = time.monotonic()
        rss_val = float(entry.get('main_rss_mib') or 0.0)
        rss_jumped = self._last_persisted_rss is None or abs(rss_val - self._last_persisted_rss) >= 20.0
        should_persist = (
            self._persist_min_interval_s <= 0.0
            or bool(anomaly)
            or tag != 'idle'
            or rss_jumped
            or (now_mono - self._last_persisted_mono) >= self._persist_min_interval_s
        )
        if should_persist:
            self._append_bounded(entry)
            self._last_persisted_mono = now_mono
            self._last_persisted_rss = rss_val
        return entry

    def _evaluate_anomaly(self, entry):
        if entry['workload'] != 'idle':
            self._consecutive_idle_breach = 0
            return ''
        if (entry['main_rss_mib'] >= self.IDLE_MAIN_RSS_WARN_MIB
                or entry['tree_rss_mib'] >= self.IDLE_TREE_RSS_WARN_MIB):
            self._consecutive_idle_breach += 1
        else:
            self._consecutive_idle_breach = 0
        if self._consecutive_idle_breach >= self.SUSTAINED_BREACH_SAMPLES:
            return 'sustained_high_idle_memory'
        recent_idle = [s for s in self._samples[-(self.MONOTONIC_SLOPE_SAMPLES - 1):] if s['workload'] == 'idle']
        if len(recent_idle) == self.MONOTONIC_SLOPE_SAMPLES - 1:
            series = [s['main_private_dirty_mib'] for s in recent_idle] + [entry['main_private_dirty_mib']]
            strictly_rising = all(b > a for a, b in zip(series, series[1:]))
            if strictly_rising and (series[-1] - series[0]) >= self.MONOTONIC_SLOPE_DELTA_MIB:
                return 'sustained_idle_private_dirty_growth'
        return ''

    def _append_bounded(self, entry):
        try:
            from . import _native
            if _native.is_available():
                res = _native.audit_append_jsonl(
                    self.path,
                    entry,
                    max_entries=self.MAX_ENTRIES,
                    with_chain=False,
                )
                if res is not None and res.get('ok'):
                    return
            self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            line = json.dumps(entry, ensure_ascii=False, separators=(',', ':')) + '\n'
            existing = []
            if self.path.is_file():
                existing = self.path.read_text(encoding='utf-8', errors='replace').splitlines()
            lines = (existing + [line.rstrip('\n')])[-self.MAX_ENTRIES:]
            tmp = self.path.with_suffix('.tmp')
            fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
            with os.fdopen(fd, 'w', encoding='utf-8') as fh:
                fh.write('\n'.join(lines) + '\n')
            os.replace(tmp, self.path)
            os.chmod(self.path, 0o600)
        except OSError:
            pass

    def summary(self):
        snap = self._last_snapshot
        if snap is None:
            return {'durum': 'henüz örnekleme yok', 'uyarı_sayısı': self._anomaly_count}
        return {
            'son_örnek': snap['time'],
            'iş_yükü': snap['workload'],
            'ana_süreç_rss_mib': snap['main_rss_mib'],
            'ana_süreç_pss_mib': snap['main_pss_mib'],
            'ana_süreç_uss_mib': snap['main_uss_mib'],
            'ana_süreç_private_dirty_mib': snap['main_private_dirty_mib'],
            'ağaç_rss_mib': snap['tree_rss_mib'],
            'ağaç_uss_mib': snap['tree_uss_mib'],
            'alt_işçi_sayısı': snap['worker_count'],
            'cgroup_mib': snap.get('cgroup_current_mib'),
            'cgroup_pik_mib': snap.get('cgroup_peak_mib'),
            'sürekli_artış_uyarısı': self._last_anomaly or 'yok',
            'toplam_uyarı': self._anomaly_count,
        }


def report(info, metrics, events, services, memory_summary=None):
    from PySide6.QtCore import qVersion
    import PySide6
    from .network.news_outcome import NEWS_REASONS
    news_results=[]
    for event in events:
        if event.get('kind')!='araştırma_tanı':
            continue
        try:detail=json.loads(event.get('detail',''))
        except (TypeError,ValueError):continue
        if not isinstance(detail,dict) or detail.get('stage')!='news_result':
            continue
        label=NEWS_REASONS.get(detail.get('reason'))
        if label:
            news_results.append({'zaman':event.get('time',''),'sonuç':label,
                                 'doğrulanan':detail.get('verified',0),'arama_isteği':detail.get('api_attempts',0)})
        if len(news_results)>=8:break
    data = {'uygulama': __version__, 'python': platform.python_version(), 'qt': qVersion(),
            'pyside': PySide6.__version__, 'yazılım': info.get('software', {}),
            'telemetri': {k: metrics.get(k) for k in ('available','cpu','ram','disk','timestamp')},
            'servisler': services,
            'haber_araştırması':news_results,
            # Error details are omitted because third-party errors can contain arbitrary personal text.
            'hata_zamanları': [e.get('time','') for e in events if e.get('kind') == 'hata'][:15]}
    if memory_summary:
        data['bellek_tanılama'] = memory_summary
    return sanitize('Yaver Linux tanılama raporu\n' + json.dumps(data, ensure_ascii=False, indent=2))


class HeapTrimScheduler:
    """One owned, coalescing trim timer. Repeated requests (conversation switches, new chats, screen
    share stops) restart the same timer instead of queueing a full gc.collect() + malloc_trim each; the
    timer dies with its owner and `stop()` closes it, so a closed Controller never trims later."""

    def __init__(self, owner, trim=None):
        from PySide6.QtCore import QTimer
        self._trim = trim
        self._timer = QTimer(owner)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(lambda: (self._trim or trim_native_heap)())
        self._closed = False

    def schedule(self, delay_ms: int = 250) -> None:
        if self._closed:
            return
        try:
            self._timer.start(max(0, int(delay_ms)))
        except RuntimeError:  # owner already deleted
            self._closed = True

    def stop(self) -> None:
        self._closed = True
        try:
            self._timer.stop()
        except RuntimeError:
            pass
