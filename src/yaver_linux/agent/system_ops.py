"""Safe, structured terminal and system inspection capabilities for CachyOS / Arch Linux.

Reuses actions/readonly.py (run_argv, capabilities, execute) and actions/disks.py.
Uses fixed /usr/bin/... argv arrays (shell=False), timeouts, cancellation, exit-status verification,
and UntrustedContent boundaries. Never exposes an unrestricted or privileged shell.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed
import hashlib
import json
import math
import os
from pathlib import Path
import re
import shutil
import selectors
import shlex
import socket
import subprocess
import stat
import tempfile
import time
from typing import Any

from ..actions.disks import disk_report
from ..actions.readonly import capabilities as system_capabilities
from ..actions.readonly import execute as readonly_execute
from ..security import PolicyError, require_normal_user
from .contracts import CapabilitySpec, RiskLevel, TrustBoundary, UntrustedContent, sanitize_external_output
from .registry import CapabilityRegistry
from ..time_format import TURKEY_TZ

UNIT_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.@\-]{0,79}(?:\.(?:service|socket|timer|target))?$")

_ISOLATED_PYTHON = (
    "/usr/bin/prlimit", "--as=268435456:268435456", "--cpu=2:2", "--nproc=1:1",
    "--fsize=1048576:1048576", "--nofile=32:32", "--core=0:0", "--", "/usr/bin/python3", "-I", "-B",
)
_VIRTUAL_PYTHON_SESSION = """#!/usr/bin/python3 -I
import os
from pathlib import Path
import subprocess
import time

Path('/tmp/.X11-unix').mkdir(mode=0o1777)
x_socket = '/tmp/.X11-unix/X30'
with subprocess.Popen(
    ['/usr/bin/Xwayland', ':30', '-shm', '-nolisten', 'tcp', '-ac'],
    stdin=subprocess.DEVNULL,
) as display:
    try:
        deadline = time.monotonic() + 4
        while not Path(x_socket).is_socket():
            if display.poll() is not None or time.monotonic() >= deadline:
                raise RuntimeError('Isolated X11 display unavailable')
            time.sleep(.05)
        inner = [
            '/usr/bin/bwrap', '--unshare-all', '--die-with-parent', '--new-session', '--clearenv',
            '--ro-bind', '/usr', '/usr', '--symlink', 'usr/lib', '/lib',
            '--symlink', 'usr/lib', '/lib64', '--dev', '/dev', '--tmpfs', '/tmp',
            '--ro-bind', x_socket, x_socket, '--ro-bind', '/input.py', '/input.py', '--ro-bind', '/workspace', '/workspace', '--ro-bind', '/app', '/app',
            '--bind', '/state', '/state', '--chdir', '/state', '--setenv', 'PATH', '/usr/bin',
            '--setenv', 'HOME', '/state', '--setenv', 'XDG_DATA_HOME', '/state',
            '--setenv', 'TMPDIR', '/state', '--setenv', 'LANG', 'C.UTF-8',
            '--setenv', 'DISPLAY', ':30', '--setenv', 'QT_QPA_PLATFORM', 'xcb',
        ]
        code = subprocess.run(inner + __PYTHON__ + __ENTRY__, timeout=5, check=False).returncode
        Path('/receipt').write_text(str(code), encoding='ascii')
    finally:
        display.terminate()
"""

# Strictly allowlisted read-only system commands (fixed /usr/bin binaries, no shell)
ALLOWLISTED_READONLY_COMMANDS: dict[str, tuple[str, list[str]]] = {
    "uname": ("Çekirdek ve mimari bilgisi", ["/usr/bin/uname", "-a"]),
    "uptime": ("Sistem çalışma süresi ve yükü", ["/usr/bin/uptime"]),
    "lsblk": ("Disk ve bölüm yapısı", ["/usr/bin/lsblk", "-o", "NAME,SIZE,TYPE,FSTYPE,MOUNTPOINTS"]),
    "ip_route": ("Ağ yönlendirme tablosu", ["/usr/bin/ip", "route", "show"]),
    "ip_addr": ("Ağ arayüzleri", ["/usr/bin/ip", "-br", "addr", "show"]),
    "failed_services": ("Başarısız sistem servisleri", ["/usr/bin/systemctl", "--no-pager", "--plain", "--failed"]),
    "failed_user_services": ("Başarısız kullanıcı servisleri", ["/usr/bin/systemctl", "--user", "--no-pager", "--plain", "--failed"]),
    "pacman_updates": ("Kayıtlı bekleyen güncellemeler", ["/usr/bin/pacman", "-Qu"]),
    "snapper_configs": ("Snapper yapılandırmaları", ["/usr/bin/snapper", "--no-dbus", "list-configs"]),
    "coredumps_recent": ("Son uygulama çökmeleri (coredumpctl)", ["/usr/bin/coredumpctl", "list", "--no-pager", "-n", "12"]),
    "gpu_pci": ("GPU PCI aygıt bilgisi", ["/usr/bin/lspci", "-nnk"]),
    "listening_sockets": ("Dinlenen ağ portları", ["/usr/bin/ss", "-tuln"]),
    "journal_errors": ("Mevcut açılıştaki kritik/hata günlükleri", ["/usr/bin/journalctl", "-b", "-p", "err..emerg", "-n", "25", "--no-pager", "-q"]),
}

PKG_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9@._+\-]{0,79}$")
APP_QUERY_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+\-]{0,63}$")

CRITICAL_PROTECTED_SERVICES = frozenset({
    "dbus.service", "dbus-broker.service", "polkit.service", "systemd-journald.service",
    "systemd-logind.service", "sddm.service", "display-manager.service", "NetworkManager.service",
    "systemd-udevd.service",
})


def run_safe_argv(
    argv: list[str],
    *,
    timeout_s: float = 8.0,
    max_bytes: int = 65536,
    cancel_event=None,
    language: str = "",
) -> dict[str, Any]:
    """Run a verified /usr/bin binary with shell=False, bounded output, cancellation, and exit verification."""
    require_normal_user()
    if not argv or not isinstance(argv, list) or not all(isinstance(a, str) for a in argv):
        raise PolicyError("Geçersiz komut argüman listesi.")
    binary = Path(argv[0])
    if not binary.is_absolute() or binary.parent != Path("/usr/bin") or not binary.is_file():
        raise PolicyError(f"İzinli sistem aracı bulunamadı: {argv[0]}")
    st = binary.stat()
    if st.st_uid != 0 or st.st_mode & 0o022:
        raise PolicyError("Sistem programının güvenli sahipliği doğrulanamadı.")

    env = {
        k: os.environ[k]
        for k in ("HOME", "XDG_RUNTIME_DIR", "DBUS_SESSION_BUS_ADDRESS", "XDG_DATA_HOME")
        if k in os.environ
    }
    env.update(PATH="/usr/bin:/bin", LC_ALL="C.UTF-8", SYSTEMD_PAGER="", PAGER="cat")
    if language:
        # Only for tools that match localized metadata (AppStream); output labels stay C.
        if not re.fullmatch(r"[a-z]{2}(_[A-Z]{2})?", language):
            raise PolicyError("Geçersiz dil kodu.")
        env["LANGUAGE"] = language
    started = time.monotonic()
    proc = subprocess.Popen(
        argv,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        stdin=subprocess.DEVNULL,
        env=env,
        cwd="/",
        shell=False,
    )
    buf = bytearray()
    deadline = started + max(0.5, min(30.0, float(timeout_s)))
    truncated = False
    try:
        with selectors.DefaultSelector() as sel:
            sel.register(proc.stdout, selectors.EVENT_READ)
            while True:
                if cancel_event and cancel_event.is_set():
                    raise PolicyError("Sistem komutu kullanıcı tarafından iptal edildi.")
                rem = deadline - time.monotonic()
                if rem <= 0:
                    raise PolicyError(f"Komut zaman aşımına uğradı ({timeout_s:.1f} sn).")
                if sel.select(min(0.1, rem)):
                    chunk = os.read(proc.stdout.fileno(), 8192)
                    if not chunk:
                        break
                    if len(buf) + len(chunk) > max_bytes:
                        buf.extend(chunk[: max(0, max_bytes - len(buf))])
                        truncated = True
                        break
                    buf.extend(chunk)
                elif proc.poll() is not None:
                    break
        if truncated:
            # Close stdout pipe BEFORE waiting/terminating so the child never deadlocks on a full OS pipe buffer.
            try:
                proc.stdout.close()
            except OSError:
                pass
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=0.35)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=1.5)
            code = 0 if proc.returncode in (0, -13, -15, 141, 143) else int(proc.returncode or 0)
        else:
            try:
                code = proc.wait(timeout=max(0.05, deadline - time.monotonic()))
            except subprocess.TimeoutExpired as exc:
                raise PolicyError(f"Komut zaman aşımına uğradı ({timeout_s:.1f} sn).") from exc
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=0.5)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=2)
        if proc.stdout and not proc.stdout.closed:
            proc.stdout.close()

    raw_text = bytes(buf).decode("utf-8", errors="replace")
    wrapped = UntrustedContent.wrap(
        TrustBoundary.TERMINAL_OUTPUT, raw_text, origin_label=shlex.join(argv), max_chars=16000
    )
    return {
        "command": shlex.join(argv),
        "exit_code": code,
        "output": wrapped.text,
        "truncated": truncated,
        "untrusted": wrapped,
        "duration_ms": max(0, int(round((time.monotonic() - started) * 1000))),
    }



def _name_acronyms(text: str) -> set[str]:
    """Initials of a program name: 'ArchiSteamFarm' → 'asf', 'Visual Studio Code' → 'vsc'."""
    words: list[str] = []
    for token in re.split(r"[^0-9A-Za-zÇĞİÖŞÜçğıöşü]+", text or ""):
        words.extend(re.findall(r"[A-ZÇĞİÖŞÜ]+(?![a-zçğıöşü])|[A-ZÇĞİÖŞÜ]?[a-zçğıöşü]+|\d+", token))
    initials = "".join(w[0] for w in words if w).casefold()
    out = {initials} if len(initials) >= 2 else set()
    for token in re.split(r"[^0-9A-Za-zÇĞİÖŞÜçğıöşü]+", text or ""):
        parts = re.findall(r"[A-ZÇĞİÖŞÜ]+(?![a-zçğıöşü])|[A-ZÇĞİÖŞÜ]?[a-zçğıöşü]+|\d+", token)
        if len(parts) >= 2:
            out.add("".join(p[0] for p in parts).casefold())
    return out


def _abbreviation_matches(needle: str, *names: str) -> bool:
    if not (2 <= len(needle) <= 6 and needle.isalnum()):
        return False
    return any(needle in _name_acronyms(n) for n in names if n)


_REBOOT_KERNEL_RE = re.compile(
    r"^(?:linux(?:-cachyos|-lts|-zen|-hardened)?)(?:$|-(?!headers|api-headers|firmware|tools|docs))",
    re.I,
)
_REBOOT_BOOT_RE = re.compile(r"^(?:amd-ucode|intel-ucode|linux-firmware(?:-[a-z0-9-]+)?|limine|grub|mkinitcpio)$", re.I)
_REBOOT_CORE_RE = re.compile(r"^(?:systemd(?:-libs)?|glibc|dbus(?:-broker)?|cryptsetup|lvm2)$", re.I)
_REBOOT_GPU_RE = re.compile(r"^(?:nvidia(?:-[a-z0-9-]+)?|mesa|vulkan-radeon|lib32-vulkan-radeon|xf86-video-[a-z0-9-]+)$", re.I)
_SESSION_RESTART_RE = re.compile(
    r"^(?:kwin|plasma-workspace|plasma-desktop|qt6-base|wayland|xorg-xwayland|pipewire|wireplumber|sddm)$",
    re.I,
)
_PKG_NAME_SAFE_RE = re.compile(r"^[A-Za-z0-9@._+\-]{1,80}$")


def _split_arch_version(raw: str) -> tuple[str, str, str]:
    """Return `(epoch, upstream, pkgrel)` from an Arch/CachyOS version string."""
    text = str(raw or "").strip()
    if not text:
        return "", "", ""
    epoch = ""
    rest = text
    if ":" in rest:
        ep, tail = rest.split(":", 1)
        if ep.isdigit():
            epoch, rest = ep, tail
    pkgrel = ""
    if "-" in rest:
        up, rel = rest.rsplit("-", 1)
        if re.fullmatch(r"\d+(?:\.\d+)?", rel):
            return epoch, up, rel
    return epoch, rest, pkgrel


def classify_version_jump(old_version: str, new_version: str) -> str:
    """Classify an update version change as major|minor|patch|pkgrel|new|removed|unknown."""
    old_v = str(old_version or "").strip()
    new_v = str(new_version or "").strip()
    if not old_v and new_v:
        return "new"
    if old_v and not new_v:
        return "removed"
    if not old_v and not new_v:
        return "unknown"
    ep_o, up_o, rel_o = _split_arch_version(old_v)
    ep_n, up_n, rel_n = _split_arch_version(new_v)
    if ep_o != ep_n:
        return "major"
    if up_o == up_n:
        return "pkgrel" if rel_o != rel_n else "same"
    nums_o = [int(x) for x in re.findall(r"\d+", up_o)[:4]]
    nums_n = [int(x) for x in re.findall(r"\d+", up_n)[:4]]
    if nums_o and nums_n:
        if nums_o[0] != nums_n[0]:
            return "major"
        if len(nums_o) > 1 and len(nums_n) > 1 and nums_o[1] != nums_n[1]:
            return "minor"
        return "patch"
    return "minor"


def classify_package_reboot_impact(pkg_name: str) -> tuple[bool, bool, str]:
    """Return `(reboot_required, session_restart_recommended, reason_tr)` for one package."""
    name = str(pkg_name or "").strip()
    if not name:
        return False, False, ""
    if _REBOOT_KERNEL_RE.match(name):
        return True, False, f"Çekirdek güncellemesi ({name})"
    if _REBOOT_BOOT_RE.match(name):
        return True, False, f"Önyükleyici/mikro-kod/firmware güncellemesi ({name})"
    if _REBOOT_CORE_RE.match(name):
        return True, False, f"Temel sistem bileşeni güncellemesi ({name})"
    if _REBOOT_GPU_RE.match(name):
        return True, True, f"Grafik sürücüsü güncellemesi ({name})"
    if _SESSION_RESTART_RE.match(name):
        return False, True, f"Masaüstü/ses oturumu bileşeni ({name})"
    return False, False, ""


def _batch_pacman_metadata(pkg_names: list[str], *, cancel_event=None) -> dict[str, dict[str, str]]:
    """Read local `URL` and `Description` metadata for up to 40 packages via zero-network `pacman -Si`/`-Qi`."""
    clean = list(dict.fromkeys(n for n in pkg_names if _PKG_NAME_SAFE_RE.fullmatch(str(n or ""))))[:40]
    if not clean or not Path("/usr/bin/pacman").is_file():
        return {}
    meta: dict[str, dict[str, str]] = {}

    def _parse_pacman_info(output: str) -> None:
        cur_name = ""
        for raw_ln in str(output or "").splitlines():
            if not raw_ln or raw_ln[0].isspace() or ":" not in raw_ln:
                continue
            key, val = raw_ln.split(":", 1)
            k = key.strip().casefold()
            v = val.strip()
            if k == "name":
                cur_name = v
                meta.setdefault(cur_name, {"upstream_url": "", "description": ""})
            elif cur_name and k == "url" and v.startswith(("http://", "https://")) and not meta[cur_name]["upstream_url"]:
                meta[cur_name]["upstream_url"] = v[:260]
            elif cur_name and k == "description" and v and not meta[cur_name]["description"]:
                meta[cur_name]["description"] = v[:200]

    for flag in ("-Si", "-Qi"):
        missing = [n for n in clean if n not in meta or not meta[n].get("upstream_url")]
        if not missing:
            break
        res = run_safe_argv(
            ["/usr/bin/pacman", flag, "--", *missing],
            timeout_s=6.0,
            max_bytes=262144,
            cancel_event=cancel_event,
        )
        if res.get("output"):
            _parse_pacman_info(res["output"])
    return meta


def build_structured_updates(
    rows: list[dict[str, str]],
    *,
    fetch_local_meta: bool = True,
    cancel_event=None,
) -> dict[str, Any]:
    """Enrich pending update rows with version jumps, reboot/session impact, and zero-network local metadata."""
    names = [str(r.get("name") or "").strip() for r in rows if isinstance(r, dict) and r.get("name")]
    meta = _batch_pacman_metadata(names, cancel_event=cancel_event) if (fetch_local_meta and names) else {}
    structured: list[dict[str, Any]] = []
    reboot_reasons: list[str] = []
    session_reasons: list[str] = []
    for row in rows[:40]:
        if not isinstance(row, dict):
            continue
        name = str(row.get("name") or "").strip()
        if not name:
            continue
        old_v = str(row.get("old_version") or row.get("old") or "").strip()
        new_v = str(row.get("new_version") or row.get("new") or "").strip()
        jump = classify_version_jump(old_v, new_v)
        need_rb, need_sess, reason = classify_package_reboot_impact(name)
        if need_rb and reason and reason not in reboot_reasons:
            reboot_reasons.append(reason)
        if need_sess and reason and reason not in session_reasons:
            session_reasons.append(reason)
        m = meta.get(name, {})
        structured.append({
            "name": name,
            "old_version": old_v,
            "new_version": new_v,
            "version_jump": jump,
            "reboot_required": need_rb,
            "session_restart_recommended": need_sess,
            "reboot_reason": reason,
            "upstream_url": str(m.get("upstream_url") or ""),
            "description": str(m.get("description") or ""),
        })
    return {
        "structured_updates": structured,
        "reboot_required": bool(reboot_reasons),
        "reboot_reasons": reboot_reasons[:8],
        "session_restart_recommended": bool(session_reasons),
        "session_restart_reasons": session_reasons[:8],
    }


class SystemOpsService:
    """Safe, structured system inspection service for CachyOS / Arch Linux."""

    def inspect_network(self, *, probe_connectivity: bool = False, cancel_event=None) -> dict[str, Any]:
        import psutil
        addrs = psutil.net_if_addrs()
        stats = psutil.net_if_stats()
        active_if: list[str] = []
        for iface, st in stats.items():
            if iface == "lo" or not st.isup:
                continue
            ips = [
                a.address for a in addrs.get(iface, [])
                if getattr(a.family, "name", "") in ("AF_INET", "AF_INET6") and not a.address.startswith("fe80:")
            ]
            speed = f", {st.speed} Mbps" if st.speed else ""
            active_if.append(f"{iface} (açık{speed}, IP: {', '.join(ips[:2]) if ips else 'yok'})")

        route_res = run_safe_argv(["/usr/bin/ip", "route", "show", "default"], timeout_s=4.0, cancel_event=cancel_event)
        route_line = route_res["output"].splitlines()[0].strip() if route_res["exit_code"] == 0 and route_res["output"].strip() else ""
        dns_text = Path("/etc/resolv.conf").read_text(errors="ignore") if Path("/etc/resolv.conf").is_file() else ""
        nameservers = [ln.split()[1] for ln in dns_text.splitlines() if ln.strip().startswith("nameserver") and len(ln.split()) >= 2]

        probe_note = ""
        online_verified = None
        if probe_connectivity and active_if and route_line:
            try:
                with socket.create_connection(("1.1.1.1", 443), timeout=2.5):
                    online_verified = True
                    probe_note = "Dış ağ erişimi (TCP 443): Doğrulandı."
            except OSError:
                online_verified = False
                probe_note = "Dış ağ erişimi (TCP 443): Ulaşılamadı."

        if active_if and route_line:
            headline = "Ağ bağlantısı etkin ve varsayılan ağ geçidi mevcut."
        else:
            headline = "Aktif ağ bağlantısı veya varsayılan ağ geçidi bulunamadı."
        lines = [
            headline,
            f"• Aktif arayüzler: {', '.join(active_if) if active_if else 'Yok'}",
            f"• Varsayılan rota: {route_line or 'Bulunamadı'}",
            f"• DNS sunucuları: {', '.join(nameservers[:3]) if nameservers else 'Eksik'}",
        ]
        if probe_note:
            lines.append(f"• {probe_note}")
        return {
            "ok": True,
            "verified": True,
            "interfaces": active_if,
            "default_route": route_line,
            "nameservers": nameservers,
            "online_verified": online_verified,
            "summary": "\n".join(lines),
        }

    def inspect_services(
        self,
        *,
        scope: str = "both",
        state: str = "running",
        include_timers: bool = True,
        limit: int = 40,
        cancel_event=None,
    ) -> dict[str, Any]:
        """Read-only inspection of active/enabled system and user systemd services, timers, dependencies, and resource usage."""
        if scope not in ("system", "user", "both"):
            raise PolicyError("Servis kapsamı 'system', 'user' veya 'both' olmalıdır.")
        if state not in ("running", "active", "enabled", "all"):
            raise PolicyError("Servis durumu 'running', 'active', 'enabled' veya 'all' olmalıdır.")
        cap = max(5, min(80, int(limit or 40)))
        scopes = ["system", "user"] if scope == "both" else [scope]

        _CORE_PREFIXES = (
            "systemd-", "dbus", "polkit", "sddm", "plasmalogin", "getty@", "user@", "user-runtime-dir@",
            "kmod-", "lvm2-", "btrfs-", "snapper-", "limine-", "NetworkManager", "wpa_supplicant",
            "ufw", "firewalld", "pipewire", "wireplumber", "plasma-", "kwin", "xdg-desktop-portal",
            "xdg-document-portal", "xdg-permission-store", "at-spi", "dconf", "gvfs-", "kded",
            "kglobalaccel", "kactivitymanagerd", "kwallet", "gnome-keyring", "power-profiles-daemon",
            "upower", "udisks2", "rtkit-daemon", "accounts-daemon",
        )

        def _is_essential(unit_name: str) -> bool:
            if unit_name in CRITICAL_PROTECTED_SERVICES:
                return True
            low = unit_name.lower()
            return any(low.startswith(p.lower()) for p in _CORE_PREFIXES)

        def _collect_scope(sc: str) -> dict[str, Any]:
            base = ["/usr/bin/systemctl", "--user" if sc == "user" else "--system", "--no-pager", "--no-legend", "--plain"]
            if state == "enabled":
                list_cmd = base + ["list-unit-files", "--type=service", "--state=enabled"]
            elif state == "all":
                list_cmd = base + ["list-units", "--type=service", "--all"]
            else:
                list_cmd = base + ["list-units", "--type=service", f"--state={state}"]
            u_res = run_safe_argv(list_cmd, timeout_s=5.0, max_bytes=131072, cancel_event=cancel_event)
            unit_names: list[str] = []
            for ln in u_res["output"].splitlines():
                parts = ln.split()
                if parts and parts[0].endswith(".service") and parts[0] not in unit_names:
                    unit_names.append(parts[0])
            selected = unit_names[:cap]

            # Batch-fetch resource usage + reverse dependencies in ONE fast systemctl show call
            entries: list[dict[str, Any]] = []
            if selected:
                props = "Id,Description,ActiveState,SubState,UnitFileState,MainPID,MemoryCurrent,CPUUsageNSec,TasksCurrent,WantedBy,RequiredBy,TriggeredBy"
                show_res = run_safe_argv(
                    base + ["show", f"--property={props}"] + selected,
                    timeout_s=6.0,
                    max_bytes=262144,
                    cancel_event=cancel_event,
                )
                cur: dict[str, str] = {}
                blocks: list[dict[str, str]] = []
                for ln in show_res["output"].splitlines():
                    if not ln.strip():
                        if cur.get("Id"):
                            blocks.append(cur)
                        cur = {}
                        continue
                    if "=" in ln:
                        k, v = ln.split("=", 1)
                        cur[k.strip()] = v.strip()
                if cur.get("Id"):
                    blocks.append(cur)
                for b in blocks:
                    uid = b.get("Id", "")
                    mem_raw = b.get("MemoryCurrent", "")
                    mem_mib = (
                        round(int(mem_raw) / (1024 * 1024), 1)
                        if mem_raw.isdigit() and int(mem_raw) < (1 << 50)
                        else None
                    )
                    cpu_raw = b.get("CPUUsageNSec", "")
                    cpu_s = (
                        round(int(cpu_raw) / 1e9, 2)
                        if cpu_raw.isdigit() and int(cpu_raw) < (1 << 60)
                        else None
                    )
                    deps = [
                        tok
                        for field in ("RequiredBy", "WantedBy", "TriggeredBy")
                        for tok in b.get(field, "").split()
                        if tok
                    ]
                    entries.append({
                        "unit": uid,
                        "scope": sc,
                        "active": b.get("ActiveState", ""),
                        "sub": b.get("SubState", ""),
                        "unit_file_state": b.get("UnitFileState", ""),
                        "pid": int(b["MainPID"]) if b.get("MainPID", "").isdigit() else 0,
                        "memory_mib": mem_mib,
                        "cpu_seconds": cpu_s,
                        "dependents": deps[:8],
                        "essential_core": _is_essential(uid),
                        "description": b.get("Description", "")[:120],
                    })

            timers: list[str] = []
            if include_timers:
                t_res = run_safe_argv(
                    base + ["list-timers", "--all"],
                    timeout_s=4.0,
                    max_bytes=65536,
                    cancel_event=cancel_event,
                )
                for ln in t_res["output"].splitlines():
                    for tok in ln.split():
                        if tok.endswith(".timer") and tok not in timers:
                            timers.append(tok)
                            break
            return {
                "scope": sc,
                "total_found": len(unit_names),
                "services": entries,
                "timers": timers[:20],
            }

        results_by_scope: dict[str, dict[str, Any]] = {}
        if len(scopes) > 1:
            with ThreadPoolExecutor(max_workers=2) as pool:
                futs = {pool.submit(_collect_scope, sc): sc for sc in scopes}
                for fut in as_completed(futs):
                    sc = futs[fut]
                    results_by_scope[sc] = fut.result()
        else:
            results_by_scope[scopes[0]] = _collect_scope(scopes[0])

        lines = [
            f"Sistem ve Kullanıcı Servisleri İncelemesi (salt okunur · kapsam={scope}, durum={state}):",
        ]
        all_non_core: list[dict[str, Any]] = []
        for sc in scopes:
            sc_data = results_by_scope.get(sc) or {}
            svcs = list(sc_data.get("services") or [])
            timers = list(sc_data.get("timers") or [])
            sc_lbl = "Sistem" if sc == "system" else "Kullanıcı"
            non_core = [s for s in svcs if not s.get("essential_core")]
            core_cnt = len(svcs) - len(non_core)
            all_non_core.extend(non_core)
            lines.append(
                f"• {sc_lbl} servisleri: toplam {sc_data.get('total_found', len(svcs))} "
                f"(incelenen {len(svcs)}: {core_cnt} çekirdek/oturum, {len(non_core)} isteğe bağlı/ek servis; {len(timers)} aktif zamanlayıcı)"
            )
            for s in sorted(non_core, key=lambda x: (x.get("memory_mib") or 0.0), reverse=True)[:18]:
                mem_txt = f"{s['memory_mib']} MiB" if s.get("memory_mib") is not None else "RAM:?"
                cpu_txt = f"{s['cpu_seconds']} sn CPU" if s.get("cpu_seconds") is not None else ""
                dep_txt = f" · bağımlı: {', '.join(s['dependents'][:3])}" if s.get("dependents") else ""
                lines.append(
                    f"  - {s['unit']} ({s.get('unit_file_state') or s.get('active')} · {mem_txt}"
                    + (f" · {cpu_txt}" if cpu_txt else "")
                    + f"{dep_txt}) — {s.get('description') or ''}"
                )
            if timers:
                lines.append(f"  Zamanlayıcılar ({sc_lbl.lower()}): {', '.join(timers[:12])}")
        lines.append(
            "• Değerlendirme ilkesi: Çekirdek/masaüstü/güvenlik birimleri gereksiz sayılmaz. "
            "Herhangi bir ek servisi devre dışı bırakmayı önermeden önce kullanıcının o donanımı/özelliği "
            "(ör. Bluetooth, yazıcı/CUPS, sanallaştırma, yerel veritabanı, VPN, yedekleme) kullanıp kullanmadığını ve bağımlılıklarını kontrol et."
        )
        return {
            "ok": True,
            "verified": True,
            "scope": scope,
            "state": state,
            "system": results_by_scope.get("system"),
            "user": results_by_scope.get("user"),
            "optional_candidates": all_non_core[:30],
            "summary": "\n".join(lines),
        }

    def inspect_failed_services(self, *, include_user: bool = True, cancel_event=None) -> dict[str, Any]:
        sys_res = run_safe_argv(
            ["/usr/bin/systemctl", "--system", "--no-pager", "--plain", "--failed", "--no-legend"],
            timeout_s=5.0,
            cancel_event=cancel_event,
        )
        sys_units = [ln.split()[0] for ln in sys_res["output"].splitlines() if ln.strip()]
        user_units: list[str] = []
        if include_user:
            usr_res = run_safe_argv(
                ["/usr/bin/systemctl", "--user", "--no-pager", "--plain", "--failed", "--no-legend"],
                timeout_s=5.0,
                cancel_event=cancel_event,
            )
            if usr_res["exit_code"] == 0:
                user_units = [ln.split()[0] for ln in usr_res["output"].splitlines() if ln.strip()]

        if not sys_units and not user_units:
            summary = "Hem sistem hem kullanıcı kapsamında hata vermiş (failed) systemd servisi bulunmuyor."
        else:
            parts = []
            if sys_units:
                parts.append(f"Başarısız sistem servisleri ({len(sys_units)}):\n" + "\n".join(f"• {u}" for u in sys_units[:20]))
            else:
                parts.append("Başarısız sistem servisi yok.")
            if user_units:
                parts.append(f"Başarısız kullanıcı servisleri ({len(user_units)}):\n" + "\n".join(f"• {u}" for u in user_units[:20]))
            summary = "\n".join(parts)

        return {
            "ok": True,
            "verified": True,
            "system_failed": sys_units,
            "user_failed": user_units,
            "summary": summary,
        }

    def inspect_service_status(self, unit: str, *, scope: str = "system", cancel_event=None) -> dict[str, Any]:
        clean = unit.strip()
        if not UNIT_NAME_RE.fullmatch(clean):
            raise PolicyError("Geçersiz systemd birim adı.")
        if "." not in clean:
            clean += ".service"
        if scope not in ("system", "user"):
            raise PolicyError("Servis kapsamı 'system' veya 'user' olmalıdır.")

        base = ["/usr/bin/systemctl"] + (["--user"] if scope == "user" else ["--system"])
        props_res = run_safe_argv(
            base + ["show", clean, "--property=LoadState,ActiveState,SubState,UnitFileState,MainPID,Description", "--no-pager"],
            timeout_s=5.0,
            cancel_event=cancel_event,
        )
        props: dict[str, str] = {}
        for line in props_res["output"].splitlines():
            if "=" in line:
                k, v = line.split("=", 1)
                props[k.strip()] = v.strip()
        load = props.get("LoadState", "unknown")
        active = props.get("ActiveState", "unknown")
        sub = props.get("SubState", "unknown")
        enabled = props.get("UnitFileState", "unknown")
        pid = props.get("MainPID", "0")
        desc = props.get("Description", "")

        if load == "not-found":
            summary = f"{clean} ({'kullanıcı' if scope == 'user' else 'sistem'}) birimi bu sistemde bulunamadı."
        else:
            state_tr = {
                "active": "çalışıyor (active)",
                "inactive": "durmuş (inactive)",
                "failed": "hatalı (failed)",
                "activating": "başlatılıyor",
                "deactivating": "durduruluyor",
            }.get(active, active)
            summary = (
                f"{clean} ({'kullanıcı' if scope == 'user' else 'sistem'}): {state_tr} / {sub}\n"
                f"• Açılış durumu: {enabled or 'belirtilmemiş'}\n"
                + (f"• Ana PID: {pid}\n" if pid and pid != "0" else "")
                + (f"• Açıklama: {desc}" if desc else "")
            ).strip()
        return {
            "ok": True,
            "verified": True,
            "unit": clean,
            "scope": scope,
            "properties": props,
            "summary": summary,
        }

    def inspect_display_modes(self) -> dict[str, Any]:
        """Read KScreen's connected outputs, compositor-selected modes, Wayland scale, and DPI."""
        forced_font_dpi: int | None = None
        try:
            kcmfonts = Path.home() / ".config" / "kcmfonts"
            if kcmfonts.is_file():
                in_general = False
                for raw_line in kcmfonts.read_text(encoding="utf-8", errors="ignore").splitlines():
                    line = raw_line.strip()
                    if line.startswith("[") and line.endswith("]"):
                        in_general = line.lower() == "[general]"
                    elif in_general and line.startswith("forceFontDPI="):
                        val = int(line.split("=", 1)[1].strip())
                        if val > 0:
                            forced_font_dpi = val
        except (OSError, ValueError):
            forced_font_dpi = None

        try:
            result = subprocess.run(
                ["/usr/bin/kscreen-doctor", "-j"], capture_output=True, text=True, timeout=3,
                check=True,
            )
            outputs = json.loads(result.stdout)["outputs"]
            displays = []
            for output in outputs:
                if not output.get("connected"):
                    continue
                modes = []
                for mode in output.get("modes", []):
                    width, height = (int(mode["size"][key]) for key in ("width", "height"))
                    refresh = float(mode["refreshRate"])
                    if width > 0 and height > 0 and math.isfinite(refresh) and refresh > 0:
                        modes.append({"id": str(mode["id"]), "width": width, "height": height, "refresh_hz": refresh})
                current = next((m for m in modes if m["id"] == str(output.get("currentModeId"))), None)
                if not output.get("enabled"):
                    current = None
                raw_scale = output.get("scale")
                scale = float(raw_scale) if isinstance(raw_scale, (int, float)) and math.isfinite(float(raw_scale)) and float(raw_scale) > 0 else 1.0
                scale_percent = int(round(scale * 100.0))
                effective_dpi = round(96.0 * scale, 1)
                size_mm_raw = output.get("sizeMM") if isinstance(output.get("sizeMM"), dict) else {}
                width_mm = int(size_mm_raw.get("width") or 0)
                height_mm = int(size_mm_raw.get("height") or 0)
                physical_dpi = None
                if current and width_mm > 0 and height_mm > 0:
                    dpi_x = current["width"] / (width_mm / 25.4)
                    dpi_y = current["height"] / (height_mm / 25.4)
                    physical_dpi = round((dpi_x + dpi_y) / 2.0, 1)
                displays.append({
                    "connector": str(output["name"]),
                    "enabled": bool(output.get("enabled")),
                    "primary": output.get("priority") == 1,
                    "current_mode": current,
                    "scale": scale,
                    "scale_percent": scale_percent,
                    "effective_dpi": effective_dpi,
                    "physical_size_mm": {"width": width_mm, "height": height_mm} if width_mm > 0 and height_mm > 0 else None,
                    "physical_dpi": physical_dpi,
                    "hdr": bool(output.get("hdr")),
                    "wcg": bool(output.get("wcg")),
                    "rotation": output.get("rotation"),
                    "modes": modes,
                    "max_refresh_hz": max((m["refresh_hz"] for m in modes), default=None),
                    "max_current_resolution_hz": max((
                        m["refresh_hz"] for m in modes
                        if current and (m["width"], m["height"]) == (current["width"], current["height"])
                    ), default=None),
                })
        except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError, AttributeError):
            displays = []
        lines = []
        for display in displays:
            current = display["current_mode"]
            mode_text = (f'{current["width"]}×{current["height"]} @ {current["refresh_hz"]:g} Hz'
                         if current else 'etkin mod doğrulanamadı')
            max_hz = display["max_refresh_hz"]
            current_max = display["max_current_resolution_hz"]
            highest = f'{max_hz:g} Hz' if max_hz is not None else 'doğrulanamadı'
            at_resolution = f' · etkin çözünürlükte üst sınır {current_max:g} Hz' if current_max is not None else ''
            scale_text = f' · ölçek %{display["scale_percent"]} ({display["scale"]:g}x · etkin {display["effective_dpi"]:g} DPI)'
            phys_text = f' · fiziksel ~{display["physical_dpi"]:g} DPI' if display.get("physical_dpi") is not None else ''
            lines.append(
                f'{display["connector"]}: {mode_text}{scale_text}{phys_text} · bildirilen en yüksek {highest}{at_resolution}'
            )
        if displays:
            font_dpi_text = f'{forced_font_dpi} DPI' if forced_font_dpi else 'varsayılan (zorlanmamış)'
            lines.append(f'KDE yazı tipi zorunlu DPI (kcmfonts): {font_dpi_text}')
        return {
            "ok": bool(displays),
            "verified": bool(displays),
            "displays": displays,
            "forced_font_dpi": forced_font_dpi,
            "source": "kscreen-doctor -j",
            "summary": "\n".join(lines) or "KDE KScreen üzerinden bağlı ekran kipleri doğrulanamadı.",
        }

    def inspect_hardware_inventory(
        self,
        *,
        include_usb: bool = True,
        include_audio: bool = True,
        include_network: bool = True,
        include_services: bool = False,
    ) -> dict[str, Any]:
        """Collect unified, unprivileged hardware, motherboard, BIOS/UEFI, GPU, RAM, storage, network, audio, USB, and OS inventory."""
        from ..system_info import collect_hardware_and_system_inventory

        inv = collect_hardware_and_system_inventory(
            include_usb=bool(include_usb),
            include_audio=bool(include_audio),
            include_network=bool(include_network),
            include_services=bool(include_services),
        )
        cpu = inv.get("cpu") or {}
        mb = inv.get("motherboard") or {}
        bios = inv.get("bios") or {}
        gpus = (inv.get("gpus") or {}).get("devices") or []
        ram = inv.get("ram") or {}
        storage = (inv.get("storage") or {}).get("devices") or []
        net = inv.get("network") or {}
        audio = inv.get("audio") or {}
        usb = inv.get("usb") or {}
        os_info = inv.get("os") or {}
        fw_pkgs = inv.get("drivers_firmware") or {}

        gpu_lines = []
        for g in gpus[:4]:
            vram_str = f", VRAM {g['vram_total_gib']} GiB" if g.get("vram_total_gib") else ""
            drv_str = f", sürücü: {g['driver']}" if g.get("driver") else ""
            pci_str = f" [{g['pci_id']}]" if g.get("pci_id") else ""
            exact = str(g.get("exact_model") or "").strip()
            vk_ver = str(g.get("driver_version") or "").strip()
            vk_note = f" ({vk_ver})" if vk_ver else ""
            if exact:
                gpu_lines.append(f"{exact}{vk_note} — PCI: {g.get('name', 'GPU')}{pci_str}{vram_str}{drv_str}")
            else:
                gpu_lines.append(f"{g.get('name', 'GPU')}{pci_str}{vram_str}{drv_str}")

        disk_lines = []
        for d in storage[:6]:
            tot_gib = round(d["total"] / (1024 ** 3), 1) if isinstance(d.get("total"), int) and d["total"] > 0 else None
            parts = ", ".join(
                f"{p['mountpoint']} ({p['fstype']}, boş {p['freeGiB']}/{p['totalGiB']} GiB)"
                for p in (d.get("partitions") or [])[:4]
            )
            disk_lines.append(
                f"{d.get('name', '')}: {d.get('model', 'Model bilinmiyor')} ({d.get('type', '?')}"
                + (f", {tot_gib} GiB" if tot_gib else "")
                + (f" — {parts}" if parts else "")
                + ")"
            )

        net_lines = [
            f"{i['name']} ({'açık' if i.get('up') else 'kapalı'}"
            + (f", {i['speed_mbps']} Mbps" if i.get("speed_mbps") else "")
            + ")"
            for i in (net.get("interfaces") or [])[:6]
        ]

        lines = [
            f"Sistem ve Donanım Envanteri (ayrıcalıksız sysfs/procfs/DMI · {inv.get('collected_at', '')}):",
            f"• İşlemci (CPU): {cpu.get('model', 'Doğrulanamadı')} ({cpu.get('architecture', '?')}, {cpu.get('physical_cores', '?')} çekirdek / {cpu.get('logical_threads', '?')} iş parçacığı)"
            + (f" [kaynak: {cpu.get('source')}]" if cpu.get("source") else ""),
            f"• Anakart: {mb.get('display', 'Doğrulanamadı')}"
            + (f" · Üretici: {mb.get('vendor')}" if mb.get("vendor") else "")
            + (f" · Model: {mb.get('model')}" if mb.get("model") else "")
            + (f" · Revizyon: {mb.get('revision')}" if mb.get("revision") else " · Revizyon: DMI'da belirtilmemiş")
            + f" [kaynak: {mb.get('source', '/sys/class/dmi/id')}]",
            f"• BIOS / UEFI: {bios.get('display', 'Doğrulanamadı')} · Sürüm: {bios.get('version') or 'bilinmiyor'} · Tarih: {bios.get('date') or 'bilinmiyor'} · Kip: {bios.get('boot_mode', '?')} [kaynak: {bios.get('source', '/sys/class/dmi/id')}]",
            f"• Ekran Kartı (GPU): {'; '.join(gpu_lines) if gpu_lines else 'Doğrulanamadı'}",
            "• Bellek (RAM): "
            + (f"Takılı toplam {ram['installed_gib']} GiB (udev/SMBIOS). " if 'installed_gib' in ram
               else "Takılı toplam doğrulanamadı. ")
            + f"İşletim sisteminin gördüğü {ram.get('usable_gib', '?')} GiB kullanılabilir toplam (kullanılan {ram.get('used_gib', '?')} GiB / %{ram.get('used_percent', '?')}, boş {ram.get('available_gib', '?')} GiB; Swap {ram.get('swap_used_gib', 0)}/{ram.get('swap_total_gib', 0)} GiB). Fiziksel DIMM modül/üretici/parça numarası/DDR/MHz bilgisi ayrıcalıksız sysfs'te yok; Root modunda onaylı `system.privileged_hardware_info(target=\"ram_dmi\")` ile salt okunur dmidecode sorgulanabilir.",
            f"• Depolama: {'; '.join(disk_lines) if disk_lines else 'Doğrulanamadı'}",
            f"• İşletim Sistemi / Masaüstü: {os_info.get('distribution', '?')} · Çekirdek {os_info.get('kernel', '?')} · {os_info.get('desktop', '?')} ({os_info.get('plasmaVersion', '?')}) · Oturum: {os_info.get('session', '?')}",
        ]
        if net_lines or net.get("pci_adapters"):
            lines.append(f"• Ağ: {', '.join(net_lines) or 'aktif arayüz yok'}" + (f" · PCI: {'; '.join((net.get('pci_adapters') or [])[:3])}" if net.get("pci_adapters") else ""))
        if audio.get("available"):
            lines.append(f"• Ses ({audio.get('backend', 'ses')}): Varsayılan çıkış: {audio.get('default_sink') or 'bilinmiyor'} · Giriş: {audio.get('default_source') or 'bilinmiyor'}")
            alsa_cards = audio.get("cards") or []
            if alsa_cards:
                card_parts = [
                    f"{c.get('card', '?')} ({c.get('description') or c.get('id') or '?'}) [sürücü: {c.get('driver') or 'bilinmiyor'}, veri yolu: {c.get('bus') or '?'}]"
                    for c in alsa_cards[:8]
                ]
                lines.append("• ALSA / Çekirdek Ses Kartları ve Sürücüleri: " + "; ".join(card_parts))
        if usb.get("devices"):
            lines.append(f"• USB Aygıtları ({len(usb['devices'])}): " + "; ".join(usb["devices"][:6]))
        if usb.get("driver_tree"):
            lines.append("• USB Çekirdek Sürücü Bağlamaları (lsusb -t): " + "; ".join(usb["driver_tree"][:8]))
        if fw_pkgs:
            lines.append("• Temel Sürücü/Firmware Paketleri: " + ", ".join(f"{k} {v}" for k, v in sorted(fw_pkgs.items())))
        if include_services:
            lines.append(f"• Başarısız Sistem Servisleri: {', '.join(inv.get('failed_services') or []) or 'Yok'}")
        lines.append(f"• Gizlilik Notu: {inv.get('privacy_note', '')}")

        return {
            "ok": True,
            "verified": True,
            "inventory": inv,
            "summary": "\n".join(lines),
        }

    @staticmethod
    def _build_desktop_app_index() -> dict[str, str]:
        """Lightweight map of desktop-id/exec-stem -> human display name from standard XDG .desktop files."""
        index: dict[str, str] = {}
        dirs = (
            Path("/usr/share/applications"),
            Path("/usr/local/share/applications"),
            Path.home() / ".local/share/applications",
        )
        for d in dirs:
            if not d.is_dir():
                continue
            try:
                entries = list(d.glob("*.desktop"))[:400]
            except OSError:
                continue
            for fp in entries:
                try:
                    name = ""
                    exec_cmd = ""
                    in_main = False
                    for ln in fp.read_text(encoding="utf-8", errors="ignore").splitlines():
                        s = ln.strip()
                        if s.startswith("["):
                            in_main = (s == "[Desktop Entry]")
                            continue
                        if not in_main:
                            continue
                        if not name and s.startswith("Name="):
                            name = s.split("=", 1)[1].strip()[:80]
                        elif not exec_cmd and s.startswith("Exec="):
                            exec_cmd = s.split("=", 1)[1].strip()
                        if name and exec_cmd:
                            break
                    if not name:
                        continue
                    stem = fp.stem.casefold()
                    index.setdefault(stem, name)
                    if "." in stem:
                        index.setdefault(stem.rsplit(".", 1)[-1], name)
                    if exec_cmd:
                        tok = shlex.split(exec_cmd)[0] if exec_cmd else ""
                        if tok in ("env", "/usr/bin/env"):
                            parts = shlex.split(exec_cmd)
                            tok = next((p for p in parts[1:] if "=" not in p and not p.startswith("-")), "")
                        exe_base = Path(tok).name.casefold() if tok else ""
                        if exe_base and exe_base not in ("sh", "bash", "python", "python3", "flatpak", "xdg-open"):
                            index.setdefault(exe_base, name)
                except (OSError, ValueError):
                    continue
        return index

    @staticmethod
    def _extract_cgroup_app(pid: int) -> str:
        """Read /proc/<pid>/cgroup and extract KDE/systemd application unit name if present."""
        try:
            text = Path(f"/proc/{pid}/cgroup").read_text(encoding="utf-8", errors="ignore")
        except OSError:
            return ""
        for ln in text.splitlines():
            path_part = ln.split(":")[-1].strip()
            for seg in reversed(path_part.split("/")):
                if seg.startswith("app-") and seg.endswith((".scope", ".service")):
                    body = seg[4:].rsplit(".", 1)[0]
                    # Remove trailing instance UUID/PID hash (@xxxx or -<digits>)
                    body = body.split("@", 1)[0]
                    body = re.sub(r"-[0-9a-f]{8,}$", "", body)
                    body = re.sub(r"-\d+$", "", body)
                    body = body.replace("\\x2d", "-").replace("\\x2e", ".").strip("-")
                    if body:
                        return body[:80]
                if seg.endswith(".service") and not seg.startswith(("init", "user@", "session-")):
                    return seg.removesuffix(".service")[:80]
        return ""

    @staticmethod
    def _sanitize_process_cmdline(cmdline: list[str], exe_path: str) -> str:
        """Extract non-secret application/module/script attribution from argv without exposing secrets."""
        from ..memory_store import credential as has_credential

        if not cmdline:
            return ""
        secret_flag_re = re.compile(
            r"(?:token|pass|secret|key|auth|cookie|bearer|cred|session|jwt|dsn|uri)", re.I
        )
        runtime_names = {
            "python", "python3", "python3.11", "python3.12", "python3.13", "python3.14",
            "node", "nodejs", "java", "ruby", "perl", "dotnet", "electron", "deno", "bun",
        }
        base = Path(exe_path or cmdline[0]).name.casefold()
        is_generic_runtime = base in runtime_names or base.startswith(("python3.", "node"))
        if not is_generic_runtime:
            return ""

        home_str = str(Path.home())
        i = 1
        while i < len(cmdline) and i < 16:
            arg = str(cmdline[i] or "").strip()
            i += 1
            if not arg:
                continue
            if has_credential(arg) or "://" in arg:
                continue
            if arg in ("-m", "-jar", "--module"):
                if i < len(cmdline):
                    nxt = str(cmdline[i] or "").strip()
                    if nxt and not has_credential(nxt) and not secret_flag_re.search(nxt):
                        return f"{base} {arg} {nxt[:64]}"
                continue
            if arg.startswith("-"):
                if "=" in arg:
                    flag_k = arg.split("=", 1)[0]
                    if secret_flag_re.search(flag_k):
                        continue
                elif secret_flag_re.search(arg):
                    i += 1  # skip secret flag value
                continue
            # Script / entrypoint path: keep only project/package context, strip private home prefix
            p = Path(arg)
            if p.suffix in (".py", ".js", ".mjs", ".cjs", ".ts", ".jar", ".rb", ".pl", ".dll", ".asar") or "/" in arg:
                clean = arg
                if home_str and clean.startswith(home_str):
                    rel_parts = [pt for pt in Path(clean[len(home_str):].lstrip("/")).parts if pt]
                    # Keep top-level project/tool dir + filename only (never deep personal folder names)
                    if len(rel_parts) >= 2:
                        clean = f"~/{rel_parts[0]}/.../{rel_parts[-1]}"
                    elif rel_parts:
                        clean = f"~/{rel_parts[-1]}"
                else:
                    parts = [pt for pt in p.parts if pt != "/"]
                    if len(parts) > 3:
                        clean = "/".join(parts[:2]) + "/.../" + parts[-1]
                return f"{base}: {clean[:80]}"
        # Check if executable itself lives inside a recognizable project venv (e.g., ~/Projects/yaver-linux/.venv/...)
        if exe_path and home_str and exe_path.startswith(home_str):
            rel = Path(exe_path[len(home_str):].lstrip("/")).parts
            for idx, part in enumerate(rel):
                if part in (".venv", "venv", "node_modules") and idx > 0:
                    return f"{base} ({rel[idx - 1]})"
        return ""

    def inspect_processes(self, *, name_filter: str = "", limit: int = 12, group_only: bool = False) -> dict[str, Any]:
        import psutil
        uid = os.getuid()
        needle = name_filter.strip().casefold()
        desktop_index = self._build_desktop_app_index()

        raw_procs: dict[int, dict[str, Any]] = {}
        for proc in psutil.process_iter(["pid", "ppid", "name", "uids", "cpu_percent", "memory_percent", "memory_info", "status", "exe", "cmdline"]):
            try:
                inf = proc.info
                if not inf.get("uids") or inf["uids"].real != uid:
                    continue
                pid = int(inf["pid"])
                ppid = int(inf.get("ppid") or 0)
                pname = str(inf.get("name") or "")
                exe_path = str(inf.get("exe") or "")
                cmdline = list(inf.get("cmdline") or []) if isinstance(inf.get("cmdline"), (list, tuple)) else []
                mi = inf.get("memory_info")
                rss_mib = round((mi.rss / (1024 * 1024)), 1) if mi else 0.0
                shared_mib = round((getattr(mi, "shared", 0) / (1024 * 1024)), 1) if mi else 0.0
                pss_mib: float | None = None
                uss_mib: float | None = None
                try:
                    mfi = proc.memory_full_info()
                    if hasattr(mfi, "pss"):
                        pss_mib = round(mfi.pss / (1024 * 1024), 1)
                    if hasattr(mfi, "uss"):
                        uss_mib = round(mfi.uss / (1024 * 1024), 1)
                except (psutil.Error, OSError):
                    pass
                raw_procs[pid] = {
                    "pid": pid,
                    "ppid": ppid,
                    "name": pname,
                    "exe": exe_path,
                    "cmdline": cmdline,
                    "cpu": round(float(inf.get("cpu_percent") or 0.0), 1),
                    "mem": round(float(inf.get("memory_percent") or 0.0), 1),
                    "rss_mib": rss_mib,
                    "pss_mib": pss_mib,
                    "uss_mib": uss_mib,
                    "shared_mib": shared_mib,
                    "status": str(inf.get("status") or ""),
                }
            except (psutil.Error, OSError, ValueError):
                continue

        terminal_names = {
            "konsole", "yakuake", "kitty", "alacritty", "foot", "wezterm", "gnome-terminal",
        }

        def _attribute_process(entry: dict[str, Any]) -> tuple[str, str, str]:
            """Resolve (owner_app, attribution_evidence, sanitized_runtime_hint) using safe OS signals."""
            pid = entry["pid"]
            pname = entry["name"]
            exe_path = entry["exe"]
            hint = self._sanitize_process_cmdline(entry["cmdline"], exe_path)
            cg = self._extract_cgroup_app(pid)

            # A verified executable identity outranks a scope inherited from the launcher.
            executable_key = Path(exe_path).name.casefold() if exe_path else pname.casefold()
            for key in (executable_key, pname.casefold()):
                if key in desktop_index:
                    return desktop_index[key], f"desktop:{key}", hint
            if hint:
                return hint, "cmdline_sanitized", hint

            # Terminal scopes describe the launcher, not ownership of its child processes.
            process_key = Path(exe_path).name.casefold() if exe_path else pname.casefold()
            terminal_scope = cg.casefold().split(".")[-1] in terminal_names
            # 1. Direct desktop entry match from cgroup scope.
            if cg and (not terminal_scope or process_key == cg.casefold().split(".")[-1]):
                cg_low = cg.casefold()
                for key in (cg_low, cg_low.rsplit(".", 1)[-1], cg_low.split("-", 1)[0]):
                    if key in desktop_index:
                        return desktop_index[key], f"cgroup:{cg}", hint
                if not cg_low.startswith(("plasma-plasmashell", "app-org.kde.konsole")):
                    # Clean readable cgroup scope name (ignore generic shells/session wrappers for runtime sub-apps)
                    if not any(g in cg_low for g in ("konsole", "yakuake", "kitty", "alacritty", "tmux", "ssh", "bash", "zsh")):
                        return cg, f"cgroup:{cg}", hint

            # 2. Sanitized cmdline/venv attribution for generic runtimes (python, node, java, etc.)
            if hint:
                return hint, "cmdline_sanitized", hint

            # 3. Direct desktop entry match by executable/process name
            exe_stem = Path(exe_path).name.casefold() if exe_path else pname.casefold()
            for cand in (exe_stem, pname.casefold()):
                if cand in desktop_index:
                    return desktop_index[cand], f"desktop:{cand}", hint

            # 4. Parent ancestry walk (up to 4 hops) for helper/worker/renderer/WebKit children
            cur_ppid = entry["ppid"]
            hops = 0
            while cur_ppid and cur_ppid in raw_procs and hops < 4:
                parent = raw_procs[cur_ppid]
                p_low = parent["name"].casefold()
                p_exe = Path(parent["exe"]).name.casefold() if parent["exe"] else p_low
                p_hint = self._sanitize_process_cmdline(parent["cmdline"], parent["exe"])
                if p_low not in terminal_names and p_exe not in terminal_names and p_low not in (
                    "systemd", "bash", "zsh", "fish", "sh", "kwin_wayland", "plasmashell",
                ):
                    if p_exe in desktop_index:
                        return desktop_index[p_exe], f"parent:{parent['name']}({parent['pid']})", hint or p_hint
                    if p_hint:
                        return p_hint, f"parent_runtime:{parent['name']}({parent['pid']})", hint or p_hint
                    if p_low != pname.casefold():
                        return parent["name"], f"parent:{parent['name']}({parent['pid']})", hint
                cur_ppid = parent["ppid"]
                hops += 1

            # 5. Fallback to process name itself (honestly marked)
            if terminal_scope:
                return pname or "Bilinmeyen süreç", "terminal_scope_child", hint
            if cg:
                return f"{pname} ({cg})", f"cgroup_fallback:{cg}", hint
            return pname or "Bilinmeyen süreç", "process_name_only", hint

        rows: list[dict[str, Any]] = []
        grouped: dict[str, dict[str, Any]] = {}
        pss_supported = False
        for entry in raw_procs.values():
            owner_app, evidence, hint = _attribute_process(entry)
            if needle:
                exe_name = Path(str(entry.get("exe") or "")).name
                hay = f"{entry['name']} {exe_name} {owner_app} {hint} {evidence}".casefold()
                # Users name programs by abbreviation ("ASF" for ArchiSteamFarm, "VSC" for Visual Studio Code);
                # a pure substring test reported a running program as stopped (2026-12-12 live).
                if needle not in hay and not _abbreviation_matches(needle, entry["name"], exe_name, owner_app):
                    continue
            if entry["pss_mib"] is not None:
                pss_supported = True
            row = {
                "pid": entry["pid"],
                "ppid": entry["ppid"],
                "name": entry["name"],
                "owner_app": owner_app,
                "attribution_evidence": evidence,
                "runtime_hint": hint,
                "cpu": entry["cpu"],
                "mem": entry["mem"],
                "rss_mib": entry["rss_mib"],
                "pss_mib": entry["pss_mib"],
                "uss_mib": entry["uss_mib"],
                "shared_mib": entry["shared_mib"],
                "status": entry["status"],
            }
            rows.append(row)
            g = grouped.setdefault(
                owner_app,
                {
                    "owner_app": owner_app,
                    "name": owner_app,
                    "count": 0,
                    "rss_mib": 0.0,
                    "pss_mib": 0.0,
                    "uss_mib": 0.0,
                    "shared_mib": 0.0,
                    "pss_available": False,
                    "pss_process_count": 0,
                    "evidence": evidence,
                    "sample_pids": [],
                },
            )
            g["count"] += 1
            g["rss_mib"] = round(g["rss_mib"] + entry["rss_mib"], 1)
            g["shared_mib"] = round(g["shared_mib"] + entry["shared_mib"], 1)
            if entry["pss_mib"] is not None:
                g["pss_mib"] = round(g["pss_mib"] + entry["pss_mib"], 1)
                g["pss_available"] = True
                g["pss_process_count"] += 1
            if entry["uss_mib"] is not None:
                g["uss_mib"] = round(g["uss_mib"] + entry["uss_mib"], 1)
            if len(g["sample_pids"]) < 4:
                g["sample_pids"].append(entry["pid"])

        rows.sort(
            key=lambda r: (r["pss_mib"] if r["pss_mib"] is not None else r["rss_mib"], r["rss_mib"], r["cpu"]),
            reverse=True,
        )
        cap = max(1, min(30, int(limit)))
        top_groups = sorted(
            grouped.values(),
            key=lambda g: (g["pss_available"], g["pss_mib"] if g["pss_available"] else g["rss_mib"], g["rss_mib"]),
            reverse=True,
        )[:min(cap, 10) if group_only else 10]
        top = rows[:cap]

        # Read real /proc/meminfo (cache vs shared vs available) and /proc/pressure/memory (PSI)
        vm = psutil.virtual_memory()
        sw = psutil.swap_memory()
        mem_breakdown = {
            "total_gib": round(vm.total / (1024 ** 3), 2),
            "available_gib": round(vm.available / (1024 ** 3), 2),
            "used_percent": round(float(vm.percent), 1),
            "buffers_mib": round(getattr(vm, "buffers", 0) / (1024 * 1024), 1),
            "cached_mib": round(getattr(vm, "cached", 0) / (1024 * 1024), 1),
            "shared_mib": round(getattr(vm, "shared", 0) / (1024 * 1024), 1),
            "swap_used_mib": round(sw.used / (1024 * 1024), 1),
            "swap_total_mib": round(sw.total / (1024 * 1024), 1),
            "pss_supported": pss_supported,
        }
        psi_mem = ""
        try:
            psi_p = Path("/proc/pressure/memory")
            if psi_p.is_file():
                psi_mem = " | ".join(ln.strip() for ln in psi_p.read_text(errors="ignore").splitlines()[:2])
        except OSError:
            pass

        if not top:
            return {
                "ok": True,
                "verified": True,
                "processes": [],
                "grouped_processes": [],
                "memory_breakdown": mem_breakdown,
                "memory_psi": psi_mem,
                "summary": f"'{name_filter}' ile eşleşen kullanıcı süreci bulunamadı." if needle else "Kullanıcı süreci listelenemedi.",
            }
        lines = [
            f"Bellek özeti: Kullanılabilir {mem_breakdown['available_gib']}/{mem_breakdown['total_gib']} GiB (%{mem_breakdown['used_percent']} kullanım) · "
            f"Sayfa önbelleği (cached): {mem_breakdown['cached_mib']} MiB · Paylaşılan (shmem): {mem_breakdown['shared_mib']} MiB · "
            f"Swap: {mem_breakdown['swap_used_mib']}/{mem_breakdown['swap_total_mib']} MiB"
            + (f"\nBellek basıncı (PSI): {psi_mem}" if psi_mem else ""),
            f"Uygulama grupları gösterim sınırından önce eşleşen {len(rows)} kullanıcı sürecinin tamamından hesaplandı. "
            "Gruplar PSS ile sıralanır; PSS yoksa RSS değeri ayrı gösterilir. "
            "Yüksek bellek kullanımı sürecin gereksiz olduğu anlamına gelmez.",
        ]
        for g in top_groups:
            pss_txt = (f"PSS {g['pss_mib']} MiB ({g['pss_process_count']}/{g['count']} süreç ölçüldü), "
                       f"USS {g['uss_mib']} MiB, ") if g["pss_available"] else ""
            lines.append(
                f"  - {g['owner_app']} ({g['count']} süreç): {pss_txt}RSS toplamı ~{g['rss_mib']} MiB [kanıt: {g['evidence']}]"
            )
        if not group_only:
            lines.append(f"Tekil en yüksek süreçler ({len(top)} / {len(rows)}):")
        for r in ([] if group_only else top):
            pss_txt = f"PSS {r['pss_mib']} MiB, USS {r['uss_mib']} MiB, " if r["pss_mib"] is not None else ""
            hint_txt = f" · sahip: {r['owner_app']} [{r['attribution_evidence']}]"
            lines.append(
                f"• {r['name']} (PID {r['pid']}, {pss_txt}RSS {r['rss_mib']} MiB, RAM %{r['mem']:.1f}, CPU %{r['cpu']:.1f}{hint_txt})"
            )
        return {
            "ok": True,
            "verified": True,
            "summary": "\n".join(lines),
            "grouped_processes": top_groups,
            "matched_process_count": len(rows),
            "memory_breakdown": mem_breakdown,
            "memory_psi": psi_mem,
            "processes": [] if group_only else top,
        }

    def inspect_disks(self) -> dict[str, Any]:
        report = disk_report()
        return {
            "ok": True,
            "verified": True,
            "disks": report.get("disks", []),
            "warnings": report.get("disk_warnings", []),
            "summary": report.get("text", "Disk bilgisi okunamadı."),
        }

    def inspect_diagnostics(self) -> dict[str, Any]:
        info = system_capabilities()
        slow = readonly_execute("system.slowness", {}, structured=True)
        text = slow["text"] if isinstance(slow, dict) else str(slow)
        distro = info.get("distribution", "Linux")
        kernel = info.get("kernel", "")
        pkg_mgr = info.get("packageManager", "")
        header = f"Sistem tanılama ({distro} · {kernel} · {pkg_mgr}):"
        return {
            "ok": True,
            "verified": True,
            "system": info,
            "details": slow.get("details", "") if isinstance(slow, dict) else "",
            "summary": f"{header}\n{text}",
        }

    def inspect_service_logs(self, unit: str, *, scope: str = "system", lines: int = 20, cancel_event=None) -> dict[str, Any]:
        clean = unit.strip()
        if not UNIT_NAME_RE.fullmatch(clean):
            raise PolicyError("Geçersiz systemd birim adı.")
        if "." not in clean:
            clean += ".service"
        if scope not in ("system", "user"):
            raise PolicyError("Servis kapsamı 'system' veya 'user' olmalıdır.")
        cap = max(1, min(50, int(lines)))
        argv = ["/usr/bin/journalctl"] + (["--user", "-u", clean] if scope == "user" else ["-u", clean]) + [
            "-b", "-n", str(cap), "--no-pager", "-q", "--no-full",
        ]
        res = run_safe_argv(argv, timeout_s=5.0, cancel_event=cancel_event)
        text = res["output"].strip()
        if not text or "-- No entries --" in text:
            return {
                "ok": True,
                "verified": True,
                "unit": clean,
                "scope": scope,
                "lines": [],
                "summary": f"{clean} için mevcut açılışta erişilebilir günlük kaydı bulunmadı.",
            }
        log_lines = text.splitlines()[-cap:]
        return {
            "ok": True,
            "verified": True,
            "unit": clean,
            "scope": scope,
            "lines": log_lines,
            "untrusted": res["untrusted"],
            "summary": f"{clean} son günlük kayıtları ({len(log_lines)} satır):\n" + "\n".join(log_lines[:20]),
        }

    def inspect_service_dependencies(self, unit: str, *, scope: str = "system", cancel_event=None) -> dict[str, Any]:
        clean = unit.strip()
        if not UNIT_NAME_RE.fullmatch(clean):
            raise PolicyError("Geçersiz systemd birim adı.")
        if "." not in clean:
            clean += ".service"
        if scope not in ("system", "user"):
            raise PolicyError("Servis kapsamı 'system' veya 'user' olmalıdır.")
        base = ["/usr/bin/systemctl"] + (["--user"] if scope == "user" else ["--system"])
        fwd = run_safe_argv(base + ["list-dependencies", clean, "--plain", "--no-pager"], timeout_s=5.0, cancel_event=cancel_event)
        rev = run_safe_argv(base + ["list-dependencies", clean, "--reverse", "--plain", "--no-pager"], timeout_s=5.0, cancel_event=cancel_event)
        deps = [ln.strip() for ln in fwd["output"].splitlines()[1:16] if ln.strip()]
        rev_deps = [ln.strip() for ln in rev["output"].splitlines()[1:16] if ln.strip()]
        is_critical = clean in CRITICAL_PROTECTED_SERVICES
        crit_note = " (KRİTİK sistem/oturum servisi — durdurma/yeniden başlatma oturumu etkileyebilir!)" if is_critical else ""
        summary = (
            f"{clean} bağımlılık ve etki incelemesi{crit_note}:\n"
            f"• Bağımlı olduğu birimler ({len(deps)}): {', '.join(deps[:8]) or 'Yok'}\n"
            f"• Bu servise bağlı birimler ({len(rev_deps)}): {', '.join(rev_deps[:8]) or 'Yok'}"
        )
        return {
            "ok": True,
            "verified": True,
            "unit": clean,
            "scope": scope,
            "critical": is_critical,
            "dependencies": deps,
            "reverse_dependencies": rev_deps,
            "summary": summary,
        }

    def plan_service_lifecycle(self, unit: str, action: str, *, scope: str = "system", cancel_event=None) -> dict[str, Any]:
        """Prepare safe, impact-checked service lifecycle plan (never mutates critical system services directly)."""
        clean = unit.strip()
        if not UNIT_NAME_RE.fullmatch(clean):
            raise PolicyError("Geçersiz systemd birim adı.")
        if "." not in clean:
            clean += ".service"
        if action not in ("start", "stop", "restart"):
            raise PolicyError("Desteklenen servis işlemleri: start, stop, restart.")
        if scope not in ("system", "user"):
            raise PolicyError("Servis kapsamı 'system' veya 'user' olmalıdır.")
        status = self.inspect_service_status(clean, scope=scope, cancel_event=cancel_event)
        deps = self.inspect_service_dependencies(clean, scope=scope, cancel_event=cancel_event)
        is_critical = clean in CRITICAL_PROTECTED_SERVICES
        if scope == "system":
            cmd_preview = f"/usr/bin/systemctl {action} {clean}"
            warn = (
                "UYARI: Bu kritik bir sistem/oturum servisidir; mevcut #632 yönetim yardımcısı yalnızca paket işlemleri içindir ve izinsiz genişletilmedi. "
                if is_critical
                else "Sistem servisi değişikliği için Polkit yönetim yardımcısı genişletme onayı gerekir; ana sistemde otomatik değiştirilmedi. "
            )
            return {
                "ok": True,
                "verified": True,
                "executed": False,
                "plan_only": True,
                "critical": is_critical,
                "command_preview": cmd_preview,
                "status": status.get("properties", {}),
                "summary": f"{clean} ({action}) güvenli önizleme planı:\n{warn}\nKomut önizlemesi: `{cmd_preview}`\n{deps['summary']}",
            }
        # User-scoped harmless service lifecycle can run safely under current normal UID (after Root approval!)
        res = run_safe_argv(["/usr/bin/systemctl", "--user", action, clean], timeout_s=8.0, cancel_event=cancel_event)
        after = self.inspect_service_status(clean, scope="user", cancel_event=cancel_event)
        ok = res["exit_code"] == 0
        return {
            "ok": ok,
            "verified": ok,
            "executed": True,
            "unit": clean,
            "action": action,
            "after_state": after.get("properties", {}).get("ActiveState", ""),
            "error": "" if ok else f"Kullanıcı servisi işlemi başarısız (kod {res['exit_code']}): {res['output'][:200]}",
            "summary": f"Kullanıcı servisi {clean} ({action}) uygulandı ve doğrulandı:\n{after['summary']}" if ok else f"{clean} ({action}) başarısız oldu.",
        }

    def inspect_snapshots_and_backups(self, *, cancel_event=None) -> dict[str, Any]:
        """Inspect Snapper configs, Btrfs/Limine presence, and external backup tools honestly."""
        caps = system_capabilities()
        tools = caps.get("tools", {})
        has_snapper = bool(tools.get("snapper"))
        has_btrfs = bool(tools.get("btrfs"))
        has_limine = bool(caps.get("limine_files"))
        has_restic = Path("/usr/bin/restic").is_file()
        has_borg = Path("/usr/bin/borg").is_file()

        snapper_note = "Snapper kurulu değil."
        configs: list[str] = []
        if has_snapper:
            res = run_safe_argv(["/usr/bin/snapper", "--no-dbus", "list-configs"], timeout_s=4.0, cancel_event=cancel_event)
            if res["exit_code"] == 0 and res["output"].strip():
                configs = [ln.split("|")[0].strip() for ln in res["output"].splitlines()[2:] if "|" in ln]
                snapper_note = f"Snapper yapılandırmaları: {', '.join(configs) or 'okunamadı'}"
            else:
                snapper_note = "Snapper kurulu; liste okuması root/Polkit yetkisi gerektiriyor (yetkisiz yükseltme yapılmadı)."

        ext_tools = [name for name, ok in (("Restic", has_restic), ("BorgBackup", has_borg)) if ok]
        lines = [
            "Snapshot, Harici Yedek ve Kurtarma Durumu (ayrı kapsamlar):",
            f"• Yerel Snapshot (Btrfs/Snapper): {'Mevcut' if has_snapper and has_btrfs else 'Eksik'} — {snapper_note}",
            f"• Limine önyükleme yapılandırması: {'Mevcut' if has_limine else 'Doğrulanamadı'} (aynı diskteki snapshot harici yedek değildir; /home ve /boot kapsamı ayrıdır).",
            f"• Harici Yedekleme Araçları: {', '.join(ext_tools) if ext_tools else 'Restic veya BorgBackup kurulu değil (otomatik kurulmadı)'}.",
            "• Test Edilmiş Kurtarma (Rollback): Ana sistemde otomatik rollback yasaktır; izole VM kurtarma tatbikatı planlıdır.",
        ]
        return {
            "ok": True,
            "verified": True,
            "snapper": has_snapper,
            "snapper_configs": configs,
            "limine": has_limine,
            "external_backup_tools": ext_tools,
            "summary": "\n".join(lines),
        }

    def run_allowlisted_command(self, preset: str, *, cancel_event=None) -> dict[str, Any]:
        if preset not in ALLOWLISTED_READONLY_COMMANDS:
            raise PolicyError(f"İzinli salt okunur komut listesinde değil: {preset}")
        title, argv = ALLOWLISTED_READONLY_COMMANDS[preset]
        res = run_safe_argv(argv, timeout_s=8.0, cancel_event=cancel_event)
        ok = res["exit_code"] == 0 or (preset == "pacman_updates" and res["exit_code"] == 1 and not res["output"].strip())
        body = res["output"].strip() or "(çıktı yok)"
        return {
            "ok": ok,
            "verified": True,
            "command": res["command"],
            "exit_code": res["exit_code"],
            "output": res["output"],
            "untrusted": res["untrusted"],
            "error": "" if ok else f"Komut kod {res['exit_code']} ile sonlandı.",
            "summary": f"{title} (`{res['command']}`, çıkış {res['exit_code']}):\n{body[:3000]}",
        }

    def _diagnose_focused_performance(self, *, focus: str, cancel_event=None) -> dict[str, Any]:
        """Real-time CachyOS/Linux performance & gaming/FPS bottleneck diagnosis (read-only)."""
        import psutil
        load1, load5, load15 = os.getloadavg()
        vm = psutil.virtual_memory()
        sw = psutil.swap_memory()

        # Sample CPU across processes quickly
        procs: list[dict[str, Any]] = []
        for p in psutil.process_iter(["pid", "name", "cpu_percent", "memory_info", "status"]):
            try:
                inf = p.info
                rss_mb = round((inf["memory_info"].rss if inf.get("memory_info") else 0) / (1024 * 1024), 1)
                procs.append({
                    "pid": int(inf["pid"]),
                    "name": str(inf.get("name") or ""),
                    "cpu": round(float(inf.get("cpu_percent") or 0.0), 1),
                    "rss_mb": rss_mb,
                    "status": str(inf.get("status") or ""),
                })
            except (psutil.Error, OSError):
                continue
        top_mem = sorted(procs, key=lambda r: r["rss_mb"], reverse=True)[:6]
        top_cpu = sorted(procs, key=lambda r: (r["cpu"], r["rss_mb"]), reverse=True)[:6]

        # Read AMD/DRM GPU busy, VRAM, temp, and CPU governor
        gpu_info: dict[str, Any] = {}
        for card in sorted(Path("/sys/class/drm").glob("card[0-9]/device")):
            busy_p = card / "gpu_busy_percent"
            if busy_p.is_file():
                try:
                    gpu_info["busy_percent"] = int(busy_p.read_text().strip())
                except Exception:
                    pass
                for key, fname in (("vram_used_mb", "mem_info_vram_used"), ("vram_total_mb", "mem_info_vram_total")):
                    fp = card / fname
                    if fp.is_file():
                        try:
                            gpu_info[key] = round(int(fp.read_text().strip()) / (1024 * 1024), 1)
                        except Exception:
                            pass
                for hw in (card / "hwmon").glob("hwmon*/temp1_input"):
                    try:
                        gpu_info["temp_c"] = round(int(hw.read_text().strip()) / 1000.0, 1)
                        break
                    except Exception:
                        pass
                break

        gov = ""
        gov_p = Path("/sys/devices/system/cpu/cpu0/cpufreq/scaling_governor")
        if gov_p.is_file():
            try:
                gov = gov_p.read_text().strip()
            except OSError:
                pass

        # Recent kernel/GPU/OOM warnings
        j_res = run_safe_argv(
            ["/usr/bin/journalctl", "-b", "-p", "warning..emerg", "-n", "18", "--no-pager", "-q", "--no-full"],
            timeout_s=5.0,
            cancel_event=cancel_event,
        )
        warn_lines = [ln for ln in j_res["output"].splitlines() if ln.strip()][-12:]
        relevant_warns = [
            ln for ln in warn_lines
            if any(k in ln.lower() for k in ("oom", "amdgpu", "gpu", "drm", "thermal", "throttl", "cpu", "swap", "kwin", "vulkan", "error", "reset"))
        ]

        findings: list[str] = []
        avail_gb = round(vm.available / (1024 ** 3), 2)
        total_gb = round(vm.total / (1024 ** 3), 2)
        if vm.percent >= 85:
            findings.append(f"Yüksek RAM baskısı (%{vm.percent:.1f}, boş {avail_gb} GiB / {total_gb} GiB)")
        if sw.total > 0 and sw.percent >= 60:
            findings.append(f"Yüksek swap/zram kullanımı (%{sw.percent:.1f})")
        if load1 > max(4.0, (os.cpu_count() or 4) * 0.9):
            findings.append(f"Yüksek CPU yük ortalaması ({load1:.2f})")
        if gpu_info.get("temp_c") and gpu_info["temp_c"] >= 85:
            findings.append(f"Yüksek GPU sıcaklığı ({gpu_info['temp_c']} °C — termal kısma riski)")
        if gov == "powersave":
            findings.append("CPU frekans yöneticisi 'powersave' modunda (oyun/FPS performansını düşürebilir)")
        if not findings:
            findings.append("Anlık ölçümde kritik donanım darboğazı/OOM tespit edilmedi (bu anlık ölçüm yalnızca şu anki durumu gösterir; aralıklarla oluşan anlık kasma veya oyun içi FPS düşüşlerini tek başına dışlamaz).")

        lines = [
            f"Performans ve sistem yükü tanılaması ({focus}):",
            f"• Yük ortalaması: {load1:.2f} / {load5:.2f} / {load15:.2f} · CPU yöneticisi: {gov or 'bilinmiyor'}",
            f"• Bellek: %{vm.percent:.1f} kullanımda ({avail_gb} GiB boş / {total_gb} GiB toplam) · Swap: %{sw.percent:.1f}",
        ]
        if gpu_info:
            lines.append(
                f"• GPU: yük %{gpu_info.get('busy_percent', '?')}, VRAM {gpu_info.get('vram_used_mb', '?')}/{gpu_info.get('vram_total_mb', '?')} MiB"
                + (f", sıcaklık {gpu_info['temp_c']} °C" if "temp_c" in gpu_info else "")
            )
        lines.append("• En çok RAM kullanan süreçler: " + ", ".join(f"{r['name']} ({r['rss_mb']} MiB)" for r in top_mem[:5]))
        lines.append("• Öne çıkan bulgular: " + "; ".join(findings))
        if relevant_warns:
            lines.append("• İlgili çekirdek/GPU günlük uyarıları:\n  " + "\n  ".join(relevant_warns[:5]))

        return {
            "ok": True,
            "verified": True,
            "load": [load1, load5, load15],
            "memory": {"percent": vm.percent, "available_gb": avail_gb, "total_gb": total_gb},
            "swap_percent": sw.percent,
            "cpu_governor": gov,
            "gpu": gpu_info,
            "top_memory_processes": top_mem,
            "top_cpu_processes": top_cpu,
            "findings": findings,
            "warnings": relevant_warns[:8],
            "summary": "\n".join(lines),
        }

    def diagnose_app_launch(self, app: str, *, cancel_event=None) -> dict[str, Any]:
        """Investigate why an application fails to launch (binary, permissions, ldd libs, coredumps, user journal)."""
        import shutil
        raw = app.strip()
        if not raw or len(raw) > 80:
            raise PolicyError("Geçersiz uygulama adı.")
        token = re.sub(r"[^A-Za-z0-9._+\-]", "", raw.split()[0])
        if not token or not APP_QUERY_RE.fullmatch(token):
            raise PolicyError("Uygulama adında geçersiz karakter var.")

        which_path = shutil.which(token) or ""
        missing_libs: list[str] = []
        binary_info: dict[str, Any] = {"name": token, "path": which_path, "exists": bool(which_path)}
        if which_path and Path(which_path).is_file():
            st = Path(which_path).stat()
            binary_info["executable"] = bool(os.access(which_path, os.X_OK))
            binary_info["size_bytes"] = st.st_size
            # Check ELF shared libraries with ldd (read-only)
            try:
                with Path(which_path).open("rb") as f:
                    is_elf = f.read(4) == b"\x7fELF"
                binary_info["is_elf"] = is_elf
                if is_elf and Path("/usr/bin/ldd").is_file():
                    ldd_res = run_safe_argv(["/usr/bin/ldd", which_path], timeout_s=5.0, cancel_event=cancel_event)
                    missing_libs = [ln.strip() for ln in ldd_res["output"].splitlines() if "not found" in ln]
            except OSError:
                pass

        # Check recent coredumps
        cd_matches: list[str] = []
        if Path("/usr/bin/coredumpctl").is_file():
            cd = run_safe_argv(["/usr/bin/coredumpctl", "list", "--no-pager", "-n", "20"], timeout_s=5.0, cancel_event=cancel_event)
            for ln in cd["output"].splitlines():
                if token.casefold() in ln.casefold():
                    cd_matches.append(ln.strip())

        # Check recent user journal entries mentioning the app
        j_matches: list[str] = []
        if Path("/usr/bin/journalctl").is_file():
            jr = run_safe_argv(["/usr/bin/journalctl", "--user", "-b", "-n", "80", "--no-pager", "-q", "--no-full"], timeout_s=5.0, cancel_event=cancel_event)
            for ln in jr["output"].splitlines():
                if token.casefold() in ln.casefold():
                    j_matches.append(ln.strip())

        causes: list[str] = []
        if not which_path:
            causes.append(f"'{token}' yürütülebilir dosyası PATH içinde bulunamadı (kurulu olmayabilir veya paket adı farklı olabilir).")
        elif not binary_info.get("executable"):
            causes.append(f"'{which_path}' dosyasının çalıştırma (+x) izni yok.")
        if missing_libs:
            causes.append(f"Eksik paylaşımlı kitaplık(lar) tespit edildi: {', '.join(missing_libs[:5])}")
        if cd_matches:
            causes.append(f"Son açılışta {len(cd_matches)} çökme (coredump) kaydı var.")
        if not causes:
            causes.append("İkili ve paylaşımlı kitaplıklar sağlam görünüyor; kullanıcı günlükleri veya yapılandırma incelenmeli.")

        lines = [
            f"Uygulama açılış tanılaması: {token}",
            f"• Yürütülebilir: {which_path or 'Bulunamadı'}",
            f"• Eksik kitaplıklar (ldd): {', '.join(missing_libs[:5]) if missing_libs else 'Yok'}",
            f"• İlgili coredump kayıtları: {len(cd_matches)}",
            "• Olası kök neden: " + " ".join(causes),
        ]
        if j_matches:
            lines.append("• İlgili son kullanıcı günlükleri:\n  " + "\n  ".join(j_matches[-6:]))

        return {
            "ok": True,
            "verified": True,
            "binary": binary_info,
            "missing_libs": missing_libs,
            "coredumps": cd_matches[-5:],
            "journal_matches": j_matches[-8:],
            "causes": causes,
            "summary": "\n".join(lines),
        }

    def diagnose_update_errors(self, *, cancel_event=None) -> dict[str, Any]:
        """Read-only CachyOS/Arch pacman/alpm/Limine update error diagnosis (never modifies locks/DB)."""
        import psutil
        lock_path = Path("/var/lib/pacman/db.lck")
        lock_exists = lock_path.exists()
        pacman_running = any(
            (p.info.get("name") or "").casefold() in ("pacman", "pamac", "yay", "paru", "alpm")
            for p in psutil.process_iter(["name"])
        )
        stale_lock = lock_exists and not pacman_running

        root_disk = psutil.disk_usage("/")
        boot_free_mb = None
        if Path("/boot").is_dir():
            try:
                boot_free_mb = round(psutil.disk_usage("/boot").free / (1024 * 1024), 1)
            except OSError:
                pass

        log_tail: list[str] = []
        error_lines: list[str] = []
        pac_log = Path("/var/log/pacman.log")
        if pac_log.is_file():
            try:
                raw_lines = pac_log.read_text(encoding="utf-8", errors="replace").splitlines()[-50:]
                log_tail = raw_lines[-20:]
                for ln in raw_lines:
                    low = ln.lower()
                    if any(k in low for k in ("error", "failed", "warning", "signature", "pgp", "gpg", "corrupt", "conflict", "exists in filesystem", "lock", "404")):
                        error_lines.append(ln)
            except OSError:
                pass

        limine_st = self.inspect_service_status("limine-snapper-sync.service", scope="system", cancel_event=cancel_event)
        causes: list[str] = []
        if stale_lock:
            causes.append("Eski /var/lib/pacman/db.lck kilit dosyası kalmış (aktif pacman süreci yok).")
        elif lock_exists:
            causes.append("Başka bir paket yöneticisi işlemi şu anda çalışıyor (/var/lib/pacman/db.lck aktif).")
        if root_disk.free < 2 * (1024 ** 3):
            causes.append(f"Kök (/) diskinde boş alan kritik düzeyde düşük ({round(root_disk.free/(1024**3), 2)} GiB).")
        if boot_free_mb is not None and boot_free_mb < 150:
            causes.append(f"/boot bölümünde boş alan düşük ({boot_free_mb} MiB — kernel/initramfs güncellemesi başarısız olabilir).")
        if any("signature" in e.lower() or "pgp" in e.lower() or "gpg" in e.lower() for e in error_lines):
            causes.append("Pacman logunda GPG/imza anahtarlığı hatası görüldü (archlinux-keyring/cachyos-keyring yenilemesi gerekebilir).")
        if any("exists in filesystem" in e.lower() or "conflict" in e.lower() for e in error_lines):
            causes.append("Pacman logunda dosya/paket çakışması tespit edildi.")
        if not causes:
            causes.append("Kilit dosyası, disk alanı ve son pacman.log kayıtlarında aktif bir güncelleme engeli tespit edilmedi.")

        lines = [
            "CachyOS/Arch güncelleme hata tanılaması (salt okunur):",
            f"• Pacman kilidi (/var/lib/pacman/db.lck): {'Var (aktif süreç yok — bayat kilit!)' if stale_lock else 'Var (işlem sürüyor)' if lock_exists else 'Yok'}",
            f"• Boş disk alanı: / {round(root_disk.free/(1024**3), 2)} GiB" + (f" · /boot {boot_free_mb} MiB" if boot_free_mb is not None else ""),
            f"• limine-snapper-sync: {limine_st.get('properties', {}).get('ActiveState', 'bilinmiyor')}",
            "• Tespit edilen durum: " + " ".join(causes),
        ]
        if error_lines:
            lines.append("• Son pacman.log hata/uyarı satırları:\n  " + "\n  ".join(error_lines[-6:]))

        return {
            "ok": True,
            "verified": True,
            "lock_exists": lock_exists,
            "pacman_running": pacman_running,
            "stale_lock": stale_lock,
            "root_free_gb": round(root_disk.free / (1024 ** 3), 2),
            "boot_free_mb": boot_free_mb,
            "error_lines": error_lines[-10:],
            "log_tail": log_tail[-10:],
            "causes": causes,
            "summary": "\n".join(lines),
        }

    def _cached_boot_count(self, *, cancel_event=None) -> int:
        now = time.monotonic()
        ts, cached = getattr(self, "_boot_count_cache", (0.0, 1))
        if ts > 0 and (now - ts) < 60.0:
            return cached
        b_res = run_safe_argv(["/usr/bin/journalctl", "--list-boots", "--no-pager", "-q"], timeout_s=3.0, cancel_event=cancel_event)
        if b_res["exit_code"] == 0:
            boot_lines = [ln for ln in b_res["output"].splitlines() if ln.strip()]
            cnt = max(1, len(boot_lines))
            self._boot_count_cache = (now, cnt)
            return cnt
        return cached

    def query_journal(
        self,
        *,
        unit: str = "",
        scope: str = "system",
        priority: str = "warning",
        contains: str = "",
        since: str = "",
        include_coredumps: bool = False,
        kernel_only: bool = False,
        lines: int = 30,
        offset: int = 0,
        deduplicate: bool = True,
        cancel_event=None,
    ) -> dict[str, Any]:
        """Structured bounded multi-boot journalctl query with native --grep, deduplication, pagination, and optional coredumps."""
        if scope not in ("system", "user", "both"):
            raise PolicyError("Günlük kapsamı 'system', 'user' veya 'both' olmalıdır.")
        if priority not in ("", "emerg", "alert", "crit", "err", "warning", "notice", "info"):
            raise PolicyError("Geçersiz journalctl öncelik seviyesi.")
        allowed_since = (
            "",
            "15 minutes ago",
            "30 minutes ago",
            "1 hour ago",
            "2 hours ago",
            "3 hours ago",
            "6 hours ago",
            "12 hours ago",
            "24 hours ago",
            "1 day ago",
            "2 days ago",
            "48 hours ago",
            "3 days ago",
            "5 days ago",
            "7 days ago",
            "14 days ago",
            "today",
            "yesterday",
        )
        clean_since = (since or "").strip()
        clean_since_low = clean_since.lower()
        explicit_ts = bool(re.fullmatch(r"\d{4}-\d{2}-\d{2}(?: \d{2}:\d{2}(?::\d{2})?)?", clean_since))
        if clean_since_low not in allowed_since and not explicit_ts:
            raise PolicyError(f"Desteklenmeyen zaman penceresi: '{since}'.")
        since_arg = clean_since if explicit_ts else clean_since_low

        scopes_to_query = ["system"] if kernel_only else (["system", "user"] if scope == "both" else [scope])
        all_lines: list[str] = []
        cap = max(1, min(60, int(lines)))
        off = max(0, min(500, int(offset)))
        # Keep entry count bounded and fast; native --grep filters inside journalctl so older matches are never evicted.
        fetch_n = 300 if scope == "both" else 400
        needle = contains.strip()
        needle_low = needle.casefold()
        safe_grep = re.escape(needle) if needle else ""
        any_truncated = False
        res: dict[str, Any] = {"untrusted": UntrustedContent.wrap(TrustBoundary.TERMINAL_OUTPUT, "", origin_label="journalctl")}

        def _query_one_scope(sc: str) -> tuple[dict[str, Any], list[str], bool]:
            argv = ["/usr/bin/journalctl", "--no-pager", "-q", "-o", "short-iso", "-r"]
            if since_arg:
                argv += ["--since", since_arg]
            else:
                argv.append("-b")
            if kernel_only:
                argv.append("-k")
            elif sc == "user":
                argv.append("--user")
            if unit.strip():
                clean_u = unit.strip()
                if not UNIT_NAME_RE.fullmatch(clean_u):
                    raise PolicyError("Geçersiz systemd birim adı.")
                argv += ["-u", clean_u]
            if priority:
                argv += ["-p", f"{priority}..emerg"]
            if safe_grep:
                argv += ["--grep", safe_grep, "--case-sensitive=false"]
            argv += ["-n", str(fetch_n)]
            r_sc = run_safe_argv(argv, timeout_s=8.0, max_bytes=262144, cancel_event=cancel_event)
            prefix = f"[{sc}] " if scope == "both" and not kernel_only else ""
            sc_lines = [
                f"{prefix}{ln.strip()[:420]}"
                for ln in r_sc["output"].splitlines()
                if ln.strip() and "-- No entries --" not in ln
            ]
            if len(sc_lines) >= 2:
                first_ts = re.match(r"^(?:\[(?:system|user)\]\s+)?(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})", sc_lines[0])
                last_ts = re.match(r"^(?:\[(?:system|user)\]\s+)?(\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2})", sc_lines[-1])
                if first_ts and last_ts and first_ts.group(1) > last_ts.group(1):
                    sc_lines.reverse()
            return r_sc, sc_lines, bool(r_sc.get("truncated"))

        if len(scopes_to_query) > 1:
            with ThreadPoolExecutor(max_workers=2) as pool:
                futs = [pool.submit(_query_one_scope, sc) for sc in scopes_to_query]
                for fut in futs:
                    r_sc, sc_lines, trunc = fut.result()
                    res = r_sc
                    any_truncated = any_truncated or trunc
                    all_lines.extend(sc_lines)
        else:
            r_sc, sc_lines, trunc = _query_one_scope(scopes_to_query[0])
            res = r_sc
            any_truncated = trunc
            all_lines.extend(sc_lines)

        filtered = [ln for ln in all_lines if needle_low in ln.casefold()] if needle_low else all_lines

        # Deduplicate noisy identical/burst messages while preserving order & repeat counts
        if deduplicate and filtered:
            deduped: list[str] = []
            counts: dict[str, int] = {}
            idx_map: dict[str, int] = {}
            for ln in filtered:
                # Normalize optional [system]/[user], ISO or syslog timestamp + hostname + [pid]
                norm = re.sub(r"^\[(?:system|user)\]\s+", "", ln)
                norm = re.sub(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}[^\s]*\s+\S+\s+", "", norm)
                norm = re.sub(r"^[A-Z][a-z]{2}\s+\d+\s+\d{2}:\d{2}:\d{2}\s+\S+\s+", "", norm)
                norm = re.sub(r"\[\d+\]:", "[PID]:", norm)
                if norm in idx_map:
                    counts[norm] += 1
                else:
                    idx_map[norm] = len(deduped)
                    counts[norm] = 1
                    deduped.append(ln)
            final_pool = [
                f"{ln} [×{counts[norm]} tekrar]" if counts[norm] > 1 else ln
                for ln, norm in zip(deduped, idx_map.keys())
            ]
        else:
            final_pool = list(filtered)

        total_unique = len(final_pool)
        # Paginate from most recent backwards when offset=0, or older slices when offset>0
        end_idx = max(0, total_unique - off)
        start_idx = max(0, end_idx - cap)
        matched = final_pool[start_idx:end_idx]
        has_more = start_idx > 0
        next_offset = (off + len(matched)) if has_more else 0

        boots_in_window = self._cached_boot_count(cancel_event=cancel_event) if since_arg else 1

        coredump_lines: list[str] = []
        if include_coredumps and Path("/usr/bin/coredumpctl").is_file():
            cd_argv = ["/usr/bin/coredumpctl", "list", "--no-pager", "--no-legend"]
            if since_arg:
                cd_argv += ["--since", since_arg]
            cd_res = run_safe_argv(cd_argv, timeout_s=5.0, cancel_event=cancel_event)
            if cd_res["exit_code"] == 0:
                coredump_lines = [ln.strip() for ln in cd_res["output"].splitlines() if ln.strip()][-15:]

        diagnostic_cautions: list[str] = []
        if any(
            any(src in ln.lower() for src in ("amdgpu", "kwin_wayland", "kwin", "[drm]"))
            and any(k in ln.lower() for k in (
                "modeset failed",
                "applying output configuration failed",
                "unsupported screen format",
                "atomic commit failed",
                "pageflip",
                "reg_wait timeout",
                "ring ",
                "gpu reset",
                "swapchain",
            ))
            for ln in matched
        ):
            diagnostic_cautions.append(
                "AMDGPU/DRM veya KWin ekran/grafik uyarısı veya hatası tespit edildi "
                "(modeset/atomic commit/REG_WAIT/swapchain/GPU reset); "
                "tekrar sıklığı, aktif ekran modu ve etki alanı doğrulanmadan zararsız sınıflandırılmamalıdır."
            )

        window_lbl = since_arg or "mevcut açılış (-b)"
        scope_lbl = "kernel" if kernel_only else scope
        boot_note = f", kayıtlı_açılış={boots_in_window}" if clean_since else ""
        page_note = f", kalan_eski_kayıt={start_idx} (next_offset={next_offset})" if has_more else ""
        trunc_note = ", çıktı_sınırlandı=evet" if any_truncated else ""
        summary = (
            f"Journalctl sorgusu ({scope_lbl}, aralık={window_lbl}{boot_note}, öncelik={priority or 'tümü'}..emerg, "
            f"{len(matched)}/{total_unique} tekil kayıt, ham={len(filtered)}{page_note}{trunc_note}):\n" + "\n".join(matched[:28])
            if matched
            else f"Belirtilen ölçütlerle eşleşen günlük kaydı bulunamadı ({scope_lbl}, aralık={window_lbl}{boot_note}, öncelik={priority or 'tümü'}..emerg, birim={unit or 'tümü'})."
        )
        if diagnostic_cautions:
            summary += "\nTanısal değerlendirme uyarısı:\n" + "\n".join(f"• {c}" for c in diagnostic_cautions)
        if include_coredumps:
            summary += (
                "\nUygulama çökme kayıtları (coredumpctl):\n" + "\n".join(f"• {c}" for c in coredump_lines)
                if coredump_lines
                else "\nUygulama çökme kaydı (coredumpctl): Bu aralıkta kayıt yok."
            )
        return {
            "ok": True,
            "verified": True,
            "scope": scope_lbl,
            "severity_range": f"{priority}..emerg" if priority else "all",
            "since": window_lbl,
            "unit": unit,
            "boots_in_window": boots_in_window,
            "total_matched": len(filtered),
            "unique_after_dedup": total_unique,
            "offset": off,
            "next_offset": next_offset,
            "truncated": has_more or any_truncated,
            "lines": matched,
            "diagnostic_cautions": diagnostic_cautions,
            "coredumps": coredump_lines,
            "untrusted": res["untrusted"],
            "summary": summary,
        }

    def inspect_coredumps(
        self,
        *,
        since: str = "7 days ago",
        pid: int | None = None,
        executable: str = "",
        limit: int = 8,
        cancel_event=None,
    ) -> dict[str, Any]:
        """Inspect recent user-accessible coredumps with command line, user unit, signal, and top stack frames."""
        if not Path("/usr/bin/coredumpctl").is_file():
            return {"ok": False, "verified": False, "error": "coredumpctl bu sistemde kurulu değil."}
        allowed_since = ("", "1 hour ago", "6 hours ago", "24 hours ago", "1 day ago", "3 days ago", "7 days ago", "14 days ago", "today")
        clean_since = (since or "").strip()
        if clean_since.lower() not in allowed_since and not re.fullmatch(r"\d{4}-\d{2}-\d{2}(?: \d{2}:\d{2}(?::\d{2})?)?", clean_since):
            raise PolicyError(f"Desteklenmeyen coredump zaman aralığı: '{since}'.")

        cap = max(1, min(10, int(limit or 8)))
        selected_pids: list[int] = []
        total_entries = 0
        if pid is not None:
            selected_pids = [int(pid)]
        else:
            list_argv = ["/usr/bin/coredumpctl", "list", "--no-pager", "--no-legend"]
            if clean_since:
                list_argv += ["--since", clean_since]
            l_res = run_safe_argv(list_argv, timeout_s=6.0, max_bytes=131072, cancel_event=cancel_event)
            if l_res["exit_code"] != 0 or not l_res["output"].strip():
                return {
                    "ok": True,
                    "verified": True,
                    "total_coredumps": 0,
                    "inspected": [],
                    "summary": f"Belirtilen aralıkta ({clean_since or 'tümü'}) coredump kaydı bulunamadı.",
                }
            exe_filter = (executable or "").strip().casefold()
            rows = [ln.strip() for ln in l_res["output"].splitlines() if ln.strip()]
            total_entries = len(rows)
            # Pick most recent entries (preferring distinct executables first, then filling up to cap)
            seen_exe: set[str] = set()
            distinct_first: list[int] = []
            extras: list[int] = []
            for ln in reversed(rows):
                if exe_filter and exe_filter not in ln.casefold():
                    continue
                m_pid = re.search(r"\b(\d{2,7})\s+\d+\s+\d+\s+SIG\w+", ln)
                if not m_pid:
                    continue
                row_pid = int(m_pid.group(1))
                exe_tok = next((tok for tok in reversed(ln.split()) if tok.startswith("/")), ln.split()[-1] if ln.split() else "")
                if exe_tok not in seen_exe:
                    seen_exe.add(exe_tok)
                    distinct_first.append(row_pid)
                else:
                    extras.append(row_pid)
            selected_pids = (distinct_first + extras)[:cap]

        inspected: list[dict[str, Any]] = []
        from ..memory_store import credential as _has_credential
        for target_pid in selected_pids:
            if cancel_event and cancel_event.is_set():
                break
            i_res = run_safe_argv(
                ["/usr/bin/coredumpctl", "info", str(target_pid), "--no-pager"],
                timeout_s=6.0,
                max_bytes=65536,
                cancel_event=cancel_event,
            )
            if i_res["exit_code"] != 0 or not i_res["output"].strip():
                continue
            fields: dict[str, str] = {}
            frames: list[str] = []
            in_stack = False
            for raw_ln in i_res["output"].splitlines():
                s = raw_ln.strip()
                if s.startswith("Stack trace of thread"):
                    in_stack = True
                    continue
                if in_stack:
                    if s.startswith("#") and len(frames) < 8:
                        frames.append(s[:180])
                    elif s.startswith("Stack trace of thread") or (s and not s.startswith("#") and not s.startswith("ELF")):
                        in_stack = False
                    continue
                if ":" in s:
                    k, v = s.split(":", 1)
                    k_clean = k.strip()
                    v_clean = v.strip()
                    if k_clean in ("PID", "UID", "Signal", "Timestamp", "Command Line", "Executable", "Unit", "User Unit", "Slice", "Storage"):
                        if k_clean == "Command Line" and _has_credential(v_clean):
                            v_clean = "[gizli parametre temizlendi]"
                        fields[k_clean] = v_clean[:240]
            if fields:
                inspected.append({
                    "pid": target_pid,
                    "timestamp": fields.get("Timestamp", ""),
                    "signal": fields.get("Signal", ""),
                    "executable": fields.get("Executable", ""),
                    "command_line": fields.get("Command Line", ""),
                    "user_unit": fields.get("User Unit", "") or fields.get("Unit", ""),
                    "slice": fields.get("Slice", ""),
                    "storage": fields.get("Storage", ""),
                    "top_frames": frames,
                })

        if not inspected:
            return {
                "ok": True,
                "verified": True,
                "total_coredumps": total_entries,
                "inspected": [],
                "summary": f"Ayrıntısı okunabilir coredump kaydı bulunamadı (aralık={clean_since or 'tümü'}).",
            }

        summary_lines = [
            f"Coredump ayrıntılı sahiplik incelemesi ({len(inspected)}/{total_entries or len(inspected)} kayıt, aralık={clean_since or 'tümü'}):"
        ]
        for rec in inspected:
            frame_preview = " -> ".join(rec["top_frames"][:3]) if rec["top_frames"] else "yığın izi yok"
            summary_lines.append(
                f"• PID {rec['pid']} | {rec['timestamp']} | {rec['signal']} | İkili: {rec['executable']}\n"
                f"  Komut: {rec['command_line'] or 'yok'} | Birim: {rec['user_unit'] or 'yok'}\n"
                f"  Üst yığın çerçeveleri: {frame_preview}"
            )
        wrapped = UntrustedContent.wrap(TrustBoundary.TERMINAL_OUTPUT, "\n".join(summary_lines), origin_label="coredumpctl:info")
        return {
            "ok": True,
            "verified": True,
            "total_coredumps": total_entries or len(inspected),
            "inspected": inspected,
            "untrusted": wrapped,
            "summary": "\n".join(summary_lines),
        }

    def inspect_privileged_hardware_info(
        self,
        target: str,
        *,
        cancel_event=None,
    ) -> dict[str, Any]:
        """Explicitly approved, narrow read-only privileged inspection via pkexec (NO shell, NO mutations, NO serials)."""
        require_normal_user()
        clean_target = str(target or "").strip().lower()
        if clean_target not in ("ram_dmi", "snapper_snapshots", "smart_nvme"):
            raise PolicyError("Geçersiz ayrıcalıklı salt okunur hedef. İzinli hedefler: ram_dmi, snapper_snapshots, smart_nvme.")
        if not Path("/usr/bin/pkexec").is_file():
            return {"ok": False, "verified": False, "error": "Polkit yetkilendirme aracı (pkexec) kurulu değil."}

        def _run_pkexec(argv: list[str], *, timeout_s: float = 60.0) -> tuple[int, str, str, bool]:
            if cancel_event and cancel_event.is_set():
                return 130, "", "İşlem kullanıcı tarafından iptal edildi.", True
            env = {
                k: os.environ[k]
                for k in ("HOME", "LANG", "DISPLAY", "WAYLAND_DISPLAY", "XDG_RUNTIME_DIR", "XDG_SESSION_TYPE", "DBUS_SESSION_BUS_ADDRESS")
                if k in os.environ
            }
            env["PATH"] = "/usr/bin:/bin"
            env["LC_ALL"] = "C.UTF-8"
            try:
                proc = subprocess.Popen(
                    argv,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.PIPE,
                    stdin=subprocess.DEVNULL,
                    text=True,
                    env=env,
                    cwd="/",
                    shell=False,
                )
            except OSError as exc:
                return 1, "", str(exc), False
            deadline = time.monotonic() + max(5.0, float(timeout_s))
            cancelled = False
            timed_out = False
            try:
                while proc.poll() is None:
                    if cancel_event and cancel_event.is_set():
                        cancelled = True
                        break
                    if time.monotonic() >= deadline:
                        timed_out = True
                        break
                    time.sleep(0.1)
                if cancelled or timed_out:
                    try:
                        proc.terminate()
                        proc.wait(timeout=1.0)
                    except Exception:
                        try:
                            proc.kill()
                            proc.wait(timeout=1.0)
                        except Exception:
                            pass
                    if cancelled:
                        return 130, "", "Polkit yetkilendirmesi veya okuma kullanıcı tarafından iptal edildi.", True
                    return 124, "", "Polkit yetkilendirme veya okuma zaman aşımına uğradı.", False
                out, err = proc.communicate(timeout=2.0)
                return int(proc.returncode or 0), out or "", err or "", False
            except subprocess.TimeoutExpired:
                try:
                    proc.kill()
                except Exception:
                    pass
                return 124, "", "Polkit yetkilendirme veya okuma zaman aşımına uğradı.", False
            except OSError as exc:
                return 1, "", str(exc), False

        if clean_target == "ram_dmi":
            dmidecode = shutil.which("dmidecode", path="/usr/bin:/usr/sbin")
            if not dmidecode:
                return {"ok": False, "verified": False, "error": "dmidecode bu sistemde kurulu değil."}
            rc, out, err, cancelled = _run_pkexec(["/usr/bin/pkexec", dmidecode, "-t", "16", "-t", "17"])
            if cancelled:
                return {
                    "ok": False,
                    "verified": False,
                    "authorization_cancelled": True,
                    "error": err,
                    "summary": "RAM SMBIOS (dmidecode) okuması işlem iptal edildiği için durduruldu.",
                }
            if rc == 124:
                return {
                    "ok": False,
                    "verified": False,
                    "timed_out": True,
                    "error": err,
                    "summary": "RAM SMBIOS (dmidecode) okuması Polkit zaman aşımına uğradı.",
                }
            if rc in (126, 127):
                return {
                    "ok": False,
                    "verified": False,
                    "authorization_denied": True,
                    "error": "Polkit yetkilendirmesi kullanıcı tarafından iptal edildi veya reddedildi; dmidecode çalıştırılmadı.",
                    "summary": "RAM SMBIOS (dmidecode) okuması Polkit yetkilendirmesi reddedildiği için yapılmadı.",
                }
            if rc != 0 or not out.strip():
                return {
                    "ok": False,
                    "verified": False,
                    "error": f"dmidecode okunamadı (kod {rc}): {err.strip()[:200]}",
                    "summary": f"dmidecode başarısız oldu (kod {rc}).",
                }
            array_info: dict[str, str] = {}
            modules: list[dict[str, str]] = []
            cur_section = ""
            cur_mod: dict[str, str] = {}
            # Strictly strip serial/asset/UUID identifiers for privacy
            _ALLOWED_TYPE17 = {
                "Locator", "Bank Locator", "Size", "Form Factor", "Type", "Type Detail",
                "Speed", "Configured Memory Speed", "Manufacturer", "Part Number",
                "Rank", "Configured Voltage", "Minimum Voltage", "Maximum Voltage", "Data Width", "Total Width",
            }
            for raw_ln in out.splitlines():
                s = raw_ln.strip()
                if s.startswith("Physical Memory Array"):
                    if cur_mod:
                        modules.append(cur_mod)
                        cur_mod = {}
                    cur_section = "array"
                    continue
                if s.startswith("Memory Device"):
                    if cur_mod:
                        modules.append(cur_mod)
                    cur_mod = {}
                    cur_section = "device"
                    continue
                if ":" not in s:
                    continue
                k, v = [p.strip() for p in s.split(":", 1)]
                if cur_section == "array" and k in ("Maximum Capacity", "Number Of Devices", "Error Correction Type", "Location"):
                    array_info[k] = v
                elif cur_section == "device" and k in _ALLOWED_TYPE17:
                    cur_mod[k] = v
            if cur_mod:
                modules.append(cur_mod)

            installed = [m for m in modules if m.get("Size") and "no module installed" not in m["Size"].casefold()]
            empty_slots = [m.get("Locator", "?") for m in modules if m not in installed]
            lines = [
                f"Doğrulanmış Fiziksel RAM (SMBIOS Type 16/17 · dmidecode · seri numaraları gizlendi):",
                f"• Bellek Yuvaları: {len(installed)} dolu / {array_info.get('Number Of Devices', str(len(modules)))} toplam (boş yuvalar: {', '.join(empty_slots) or 'yok'}; maks. kapasite: {array_info.get('Maximum Capacity', 'bilinmiyor')})",
            ]
            def _format_ddr_speed(raw_speed: str, mem_type: str) -> str:
                s_val = str(raw_speed or '?').strip()
                m_num = re.search(r'(\d+(?:\.\d+)?)\s*(MT/s|MHz)', s_val, re.I)
                is_ddr = 'ddr' in str(mem_type or '').casefold()
                if m_num and is_ddr:
                    num = float(m_num.group(1))
                    unit = m_num.group(2)
                    # Modern dmidecode reports DDR transfer rate in MT/s; older BIOS/dmidecode sometimes labels MT/s as MHz.
                    if unit.lower() == 'mt/s':
                        real_mhz = round(num / 2.0, 1)
                        real_str = f"{int(real_mhz)}" if real_mhz.is_integer() else f"{real_mhz}"
                        return f"{int(num) if num.is_integer() else num} MT/s (gerçek saat hızı: {real_str} MHz)"
                    return f"{s_val} (Not: DDR belleklerde aktarım hızı MT/s, gerçek I/O saat hızı yarısı MHz'dir)"
                return s_val

            for idx, m in enumerate(installed, 1):
                m_type = m.get('Type', '?')
                spd_str = _format_ddr_speed(m.get('Speed', '?'), m_type)
                cfg_str = _format_ddr_speed(m.get('Configured Memory Speed', '?'), m_type)
                lines.append(
                    f"• Modül {idx} ({m.get('Locator', '?')}): {m.get('Size', '?')} {m_type} · "
                    f"Üretici: {m.get('Manufacturer', 'bilinmiyor')} · Parça No: {m.get('Part Number', 'bilinmiyor')} · "
                    f"Hız: {spd_str} (yapılandırılmış: {cfg_str}) · "
                    f"Voltaj: {m.get('Configured Voltage', '?')} · Form: {m.get('Form Factor', '?')}"
                )
            lines.append(
                "• Birim Notu: DDR belleklerde MT/s (saniyede milyon aktarım) ile MHz (gerçek saat frekansı; MT/s'nin yarısı) farklı birimlerdir."
            )
            return {
                "ok": True,
                "verified": True,
                "target": "ram_dmi",
                "memory_array": array_info,
                "installed_modules": installed,
                "empty_slots": empty_slots,
                "total_slots": len(modules),
                "unit_note": "DDR aktarım hızı MT/s cinsindendir; gerçek saat frekansı (MHz) bunun yarısıdır.",
                "privacy_note": "Serial Number, Asset Tag ve UUID alanları dışarıda bırakıldı.",
                "summary": "\n".join(lines),
            }

        if clean_target == "snapper_snapshots":
            if not Path("/usr/bin/snapper").is_file():
                return {"ok": False, "verified": False, "error": "snapper bu sistemde kurulu değil."}
            rc, out, err, cancelled = _run_pkexec([
                "/usr/bin/pkexec", "/usr/bin/snapper", "-c", "root", "list",
                "--columns", "number,type,pre-number,date,cleanup,description",
            ])
            if cancelled:
                return {
                    "ok": False,
                    "verified": False,
                    "authorization_cancelled": True,
                    "error": err,
                    "summary": "Snapper anlık görüntü sorgusu işlem iptal edildiği için durduruldu.",
                }
            if rc == 124:
                return {
                    "ok": False,
                    "verified": False,
                    "timed_out": True,
                    "error": err,
                    "summary": "Snapper anlık görüntü sorgusu Polkit zaman aşımına uğradı.",
                }
            if rc in (126, 127):
                return {
                    "ok": False,
                    "verified": False,
                    "authorization_denied": True,
                    "error": "Polkit yetkilendirmesi reddedildi; Snapper anlık görüntüleri okunamadı.",
                    "summary": "Snapper anlık görüntü sorgusu Polkit yetkilendirmesi reddedildiği için yapılmadı.",
                }
            if rc != 0:
                return {
                    "ok": False,
                    "verified": False,
                    "error": f"Snapper listesi okunamadı (kod {rc}): {err.strip()[:200]}",
                    "summary": f"Snapper listesi okunamadı (kod {rc}).",
                }
            snap_lines = [ln.strip() for ln in out.splitlines() if ln.strip()]
            recent = snap_lines[-20:]
            return {
                "ok": True,
                "verified": True,
                "target": "snapper_snapshots",
                "snapshot_lines": recent,
                "total_rows": max(0, len(snap_lines) - 2),
                "summary": f"Snapper root anlık görüntüleri doğrulandı ({max(0, len(snap_lines) - 2)} kayıt):\n" + "\n".join(recent),
            }

        # smart_nvme
        if not any(Path("/dev").glob("nvme[0-9]n[0-9]")) and not any(Path("/dev").glob("sd[a-z]")):
            from ..ssd_health import evaluate_ssd_device
            from ..system_info import read_emmc_health
            if chips := read_emmc_health():
                views = [evaluate_ssd_device(d) for d in chips]
                return {"ok": True, "verified": any(d["smart_available"] for d in chips), "target": "smart_nvme", "drives": chips,
                        "summary": "Bu bilgisayarda SMART destekleyen disk yok; yönetici izni gerekmedi. " + " ".join(v["spoken_tr"] for v in views)}
        smartctl = shutil.which("smartctl", path="/usr/bin:/usr/sbin")
        if not smartctl:
            return {"ok": False, "verified": False, "error": "smartctl bu sistemde kurulu değil."}
        dev_candidates = sorted(Path("/dev").glob("nvme[0-9]n[0-9]")) or sorted(Path("/dev").glob("sd[a-z]"))
        if not dev_candidates:
            return {"ok": False, "verified": False, "error": "SMART okunacak blok disk aygıtı bulunamadı."}
        dev_path = str(dev_candidates[0])
        rc, out, err, cancelled = _run_pkexec(["/usr/bin/pkexec", smartctl, "-H", "-A", "-j", dev_path])
        if cancelled:
            return {
                "ok": False,
                "verified": False,
                "authorization_cancelled": True,
                "error": err,
                "summary": "Ayrıcalıklı SMART okuması işlem iptal edildiği için durduruldu.",
            }
        if rc == 124:
            return {
                "ok": False,
                "verified": False,
                "timed_out": True,
                "error": err,
                "summary": "Ayrıcalıklı SMART okuması Polkit zaman aşımına uğradı.",
            }
        if rc in (126, 127):
            return {
                "ok": False,
                "verified": False,
                "authorization_denied": True,
                "error": "Polkit yetkilendirmesi reddedildi; SMART sayaçları okunamadı.",
                "summary": "Ayrıcalıklı SMART okuması Polkit yetkilendirmesi reddedildiği için yapılmadı.",
            }
        try:
            data = json.loads(out) if out.strip() else {}
        except ValueError:
            data = {}
        if not data:
            return {"ok": False, "verified": False, "error": f"smartctl JSON çıktısı alınamadı (kod {rc}): {err.strip()[:200]}"}
        # Strip privacy-sensitive identifiers
        for secret_key in ("serial_number", "wwn", "nvme_ieee_oui_identifier"):
            data.pop(secret_key, None)
        nvme_log = data.get("nvme_smart_health_information_log") or {}
        passed = bool((data.get("smart_status") or {}).get("passed"))
        unsafe_sd = nvme_log.get("unsafe_shutdowns")
        power_cycles = nvme_log.get("power_cycles")
        err_entries = nvme_log.get("num_err_log_entries")
        from ..ssd_health import evaluate_ssd_device
        ssd_eval = evaluate_ssd_device({
            "device": dev_path,
            "model": data.get("model_name", ""),
            "passed": passed,
            "temperature_c": nvme_log.get("temperature"),
            "percentage_used": nvme_log.get("percentage_used"),
            "available_spare": nvme_log.get("available_spare"),
            "available_spare_threshold": nvme_log.get("available_spare_threshold"),
            "critical_warning": nvme_log.get("critical_warning", 0),
            "media_errors": nvme_log.get("media_errors", 0),
            "num_err_log_entries": err_entries,
            "warning_temp_time": nvme_log.get("warning_temp_time"),
            "critical_temp_time": nvme_log.get("critical_temp_time"),
            "power_on_hours": nvme_log.get("power_on_hours"),
            "power_cycles": power_cycles,
            "unsafe_shutdowns": unsafe_sd,
            "data_units_written": nvme_log.get("data_units_written"),
            "measured_at_epoch": int(time.time()),
            "source": "polkit_smartctl",
        })
        interpretation_cautions: list[str] = [
            "SMART 'PASSED' yalnızca mevcut eşiklerin aşılmadığını gösterir; gelecekteki arızaya veya kesin kalan ömre dair garanti vermez.",
        ]
        if isinstance(unsafe_sd, int) and unsafe_sd > 0:
            interpretation_cautions.append(
                f"Beklenmedik kapanma sayısı (unsafe_shutdowns={unsafe_sd}) sıfırdan büyüktür; ani güç kesintisi, zorla kapatma veya sistem kilitlenmesi kaynaklı olabilir ve nedeni doğrulanmadan 'normal' sayılmamalıdır."
            )
        summary = (
            f"Doğrulanmış SMART ({dev_path} · {data.get('model_name', '?')} · seri numarası gizlendi):\n"
            f"• SSD Sağlık Durumu: {ssd_eval['status_tr']} (SMART Eşik Denetimi: {'GEÇTİ / PASSED' if passed else 'UYARI / BAŞARISIZ'})\n"
            + (
                f"• {ssd_eval['wear_text_tr']} (Percentage Used) · Sıcaklık: {nvme_log.get('temperature', '?')} °C · "
                f"Yedek Blok: %{nvme_log.get('available_spare', '?')} · Kritik Uyarı: {nvme_log.get('critical_warning', 0)} · "
                f"Medya Hatası: {nvme_log.get('media_errors', 0)} · Hata Günlüğü Girdisi: {err_entries if err_entries is not None else '?'} · "
                f"Çalışma Saati: {nvme_log.get('power_on_hours', '?')} · Güç Döngüsü: {power_cycles if power_cycles is not None else '?'} · "
                f"Beklenmedik Kapanma (unsafe_shutdowns): {unsafe_sd if unsafe_sd is not None else '?'}\n"
                + "• Yorumlama Notları:\n"
                + "\n".join(f"  - {c}" for c in interpretation_cautions)
                if nvme_log
                else f"• Ham SMART durumu doğrulandı (kod {rc})."
            )
        )
        return {
            "ok": True,
            "verified": True,
            "target": "smart_nvme",
            "device": dev_path,
            "model_name": data.get("model_name", ""),
            "smart_passed": passed,
            "nvme_health": nvme_log,
            "ssd_health": ssd_eval,
            "spoken_text": ssd_eval["spoken_tr"],
            "interpretation_cautions": interpretation_cautions,
            "privacy_note": "Seri numarası ve WWN alanları gizlendi.",
            "summary": summary,
        }

    def read_unit_config(self, unit: str, *, scope: str = "system", cancel_event=None) -> dict[str, Any]:
        """Safely read a systemd unit file definition via `systemctl cat` (read-only, non-secret)."""
        clean = unit.strip()
        if not UNIT_NAME_RE.fullmatch(clean):
            raise PolicyError("Geçersiz systemd birim adı.")
        if "." not in clean:
            clean += ".service"
        if scope not in ("system", "user"):
            raise PolicyError("Servis kapsamı 'system' veya 'user' olmalıdır.")
        base = ["/usr/bin/systemctl"] + (["--user"] if scope == "user" else ["--system"])
        res = run_safe_argv(base + ["cat", "--no-pager", clean], timeout_s=5.0, cancel_event=cancel_event)
        ok = res["exit_code"] == 0 and bool(res["output"].strip())
        return {
            "ok": ok,
            "verified": True,
            "unit": clean,
            "scope": scope,
            "content": res["output"][:6000],
            "untrusted": res["untrusted"],
            "error": "" if ok else f"{clean} ({scope}) birim dosyası okunamadı.",
            "summary": f"{clean} ({scope}) birim tanımı:\n{res['output'][:2500]}" if ok else f"{clean} ({scope}) birim dosyası bulunamadı.",
        }

    def check_package_integrity(self, package: str, *, cancel_event=None) -> dict[str, Any]:
        """Run read-only `pacman -Qi` and `pacman -Qk` to verify package installation and file integrity."""
        clean = package.strip()
        if not PKG_NAME_RE.fullmatch(clean):
            raise PolicyError("Geçersiz paket adı.")
        qi = run_safe_argv(["/usr/bin/pacman", "-Qi", "--", clean], timeout_s=5.0, cancel_event=cancel_event)
        if qi["exit_code"] != 0:
            return {
                "ok": True,
                "verified": True,
                "installed": False,
                "package": clean,
                "summary": f"'{clean}' paketi sistemde kurulu değil.",
            }
        qk = run_safe_argv(["/usr/bin/pacman", "-Qk", "--", clean], timeout_s=6.0, cancel_event=cancel_event)
        missing_files = [ln for ln in qk["output"].splitlines() if "warning:" in ln.lower() or "no such file" in ln.lower()]
        return {
            "ok": True,
            "verified": True,
            "installed": True,
            "package": clean,
            "integrity_ok": qk["exit_code"] == 0 and not missing_files,
            "missing_files": missing_files[:15],
            "info": qi["output"][:2000],
            "summary": (
                f"'{clean}' paketi kurulu. Dosya bütünlüğü: "
                + ("Sorunsuz." if qk["exit_code"] == 0 and not missing_files else f"Eksik/bozuk dosya uyarısı ({len(missing_files)}):\n" + "\n".join(missing_files[:8]))
            ),
        }

    def inspect_executable(self, target: str, *, cancel_event=None) -> dict[str, Any]:
        """Narrowly scoped read-only inspection of a system executable outside workspace (PATH, stat, +x, ldd, pacman -Qo)."""
        import shutil
        raw = str(target or "").strip()
        if not raw or len(raw) > 160 or "\x00" in raw or ".." in raw:
            raise PolicyError("Geçersiz yürütülebilir yol veya program adı.")
        allowed_prefixes = ("/usr/bin/", "/usr/sbin/", "/bin/", "/usr/lib/", "/usr/local/bin/")
        if raw.startswith("/"):
            if not raw.startswith(allowed_prefixes):
                raise PolicyError("Salt okunur sistem yürütülebilir incelemesi yalnızca /usr/bin, /usr/lib, /bin veya /usr/local/bin altıyla sınırlıdır.")
            resolved = raw
        else:
            if not APP_QUERY_RE.fullmatch(raw):
                raise PolicyError("Geçersiz program adı.")
            resolved = shutil.which(raw) or ""

        p = Path(resolved) if resolved else None
        exists = bool(p and p.exists())
        is_file = bool(p and p.is_file())
        is_exec = bool(p and is_file and os.access(p, os.X_OK))
        symlink_to = ""
        owner_uid = None
        mode_oct = ""
        is_elf = False
        missing_libs: list[str] = []
        owning_package = ""

        if exists and p is not None:
            try:
                if p.is_symlink():
                    symlink_to = str(p.resolve())
                st = p.stat()
                owner_uid = st.st_uid
                mode_oct = oct(st.st_mode & 0o777)
                if is_file:
                    with p.open("rb") as f:
                        is_elf = f.read(4) == b"\x7fELF"
                    if is_elf and Path("/usr/bin/ldd").is_file():
                        ldd_res = run_safe_argv(["/usr/bin/ldd", str(p)], timeout_s=5.0, cancel_event=cancel_event)
                        missing_libs = [ln.strip() for ln in ldd_res["output"].splitlines() if "not found" in ln]
                    qo = run_safe_argv(["/usr/bin/pacman", "-Qo", "--", str(p)], timeout_s=4.0, cancel_event=cancel_event)
                    if qo["exit_code"] == 0:
                        owning_package = qo["output"].strip()[:160]
            except OSError:
                pass

        if not exists:
            summary = f"Sistem yürütülebiliri bulunamadı: '{raw}' (dosya mevcut değil veya PATH içinde yok)."
        else:
            summary = (
                f"Sistem yürütülebiliri incelendi: {resolved}\n"
                f"• Varlık / Çalıştırılabilir (+x): mevcut={exists}, dosya={is_file}, çalıştırılabilir={is_exec} (izin: {mode_oct}, uid: {owner_uid})\n"
                f"• ELF / Eksik kitaplık (ldd): elf={is_elf}, eksik={', '.join(missing_libs[:5]) if missing_libs else 'yok'}\n"
                f"• Sahip paket (pacman -Qo): {owning_package or 'kayıtlı paket bulunamadı'}"
            )
        return {
            "ok": True,
            "verified": True,
            "query": raw,
            "resolved_path": resolved,
            "exists": exists,
            "is_file": is_file,
            "executable": is_exec,
            "symlink_to": symlink_to,
            "mode": mode_oct,
            "owner_uid": owner_uid,
            "is_elf": is_elf,
            "missing_libs": missing_libs,
            "owning_package": owning_package,
            "summary": summary,
        }

    def diagnose_network_dns(self, host: str = "", *, probe_external: bool = True, cancel_event=None) -> dict[str, Any]:
        """Collect independent live checks with short per-command deadlines."""
        import ipaddress

        clean_host = str(host or "example.com").strip().lower()
        if (not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?)+", clean_host)
                or clean_host.endswith((".local", ".internal", ".localhost"))):
            raise PolicyError("Kamusal alan adı biçimi geçersiz.")

        def command(*args: str, timeout: float = 2.0) -> dict[str, Any]:
            try:
                return run_safe_argv(list(args), timeout_s=timeout, max_bytes=4096, cancel_event=cancel_event)
            except (PolicyError, OSError) as exc:
                return {"exit_code": -1, "output": str(exc)}

        def manager():
            state = command("/usr/bin/nmcli", "-t", "-f", "STATE,CONNECTIVITY", "general", "status")
            if state["exit_code"] == 0:
                return state["output"].strip()
            fallback = command("/usr/bin/systemctl", "is-active", "NetworkManager.service")
            return f"{fallback['output'].strip()} (bağlantı düzeyi okunamadı)"

        def routing():
            results = {}
            for family, address in (("-4", "1.1.1.1"), ("-6", "2606:4700:4700::1111")):
                route = command("/usr/bin/ip", family, "route", "get", address, timeout=1.0)
                results[family] = route["output"].strip()
                match = re.search(r"\bvia (\S+)", results[family]) if route["exit_code"] == 0 else None
                if match:
                    try:
                        gateway = str(ipaddress.ip_address(match[1]))
                    except ValueError:
                        continue
                    ping = command("/usr/bin/ping", family, "-n", "-c", "1", "-W", "1", gateway, timeout=1.5)
                    return results, gateway, ping["exit_code"] == 0
            return results, "", None

        def dns():
            result = command("/usr/bin/getent", "ahosts", clean_host, timeout=2.5)
            addresses = []
            if result["exit_code"] == 0:
                for line in result["output"].splitlines():
                    try:
                        address = str(ipaddress.ip_address(line.split()[0]))
                    except (ValueError, IndexError):
                        continue
                    if address not in addresses:
                        addresses.append(address)
            return {"host": clean_host, "resolved": bool(addresses), "addresses": addresses[:4],
                    "error": result["output"].strip()[:180] if result["exit_code"] != 0 else ""}

        def https():
            result = command("/usr/bin/curl", "-q", "--noproxy", "*", "--head", "--silent",
                             "--show-error", "--output", "/dev/null", "--write-out", "%{http_code}",
                             "--connect-timeout", "2", "--max-time", "3", "https://example.com/", timeout=3.5)
            code = result["output"].strip()
            return {"host": "example.com", "reachable": result["exit_code"] == 0 and code.isdecimal() and code != "000",
                    "detail": code[:150]}

        with ThreadPoolExecutor(max_workers=4) as pool:
            nm_future = pool.submit(manager)
            route_future = pool.submit(routing)
            dns_future = pool.submit(dns) if probe_external else None
            https_future = pool.submit(https) if probe_external else None
            nm_state = nm_future.result()
            routes, gateway, gateway_reachable = route_future.result()
            dns_res = dns_future.result() if dns_future else {}
            https_res = https_future.result() if https_future else {}
        if cancel_event and cancel_event.is_set():
            raise PolicyError("Ağ tanısı iptal edildi.")

        nameservers = []
        try:
            nameservers = re.findall(r"(?m)^\s*nameserver\s+(\S+)", Path("/etc/resolv.conf").read_text())
        except OSError:
            pass
        lines = [
            f"• NetworkManager (durum/bağlantı): {nm_state or 'Okunamadı'}",
            f"• Rota: {' | '.join(' '.join(v.split())[:180] for v in routes.values()) or 'Okunamadı'}",
            f"• Ağ geçidi: {gateway or 'Belirlenemedi'}"
            + (" · ICMP yanıtı alındı" if gateway_reachable else " · ICMP yanıtı alınamadı" if gateway else ""),
            f"• Yapılandırılmış DNS: {', '.join(nameservers[:4]) or 'Okunamadı'}",
        ]
        if probe_external:
            dns_detail = ", ".join(dns_res["addresses"]) or dns_res["error"] or "yanıt yok"
            lines.extend([f"• DNS ({clean_host}): {dns_detail}",
                          f"• HTTPS (example.com): {'erişildi' if https_res['reachable'] else 'ulaşılamadı'} ({https_res['detail'] or 'yanıt yok'})"])
        return {"ok": True, "verified": True, "network": {"routes": routes, "dns_servers": nameservers[:4]},
                "network_manager_state": nm_state, "gateway": gateway, "gateway_reachable": gateway_reachable,
                "dns_probe": dns_res, "https_probe": https_res, "summary": "\n".join(lines)}

    def measure_process_network(self, *, seconds: float = 5.0, limit: int = 10, cancel_event=None) -> dict[str, Any]:
        """Headless per-process traffic from `ss` TCP counters (see process_network)."""
        from .process_network import measure_process_network

        def run(argv, timeout):
            try:
                return run_safe_argv(list(argv), timeout_s=timeout, max_bytes=1 << 20, cancel_event=cancel_event)
            except (PolicyError, OSError) as exc:
                return {"exit_code": -1, "output": str(exc)}

        return measure_process_network(run, seconds=seconds, limit=limit, cancel_event=cancel_event)

    def measure_network_quality(self, *, download: bool = True, cancel_event=None) -> dict[str, Any]:
        """Measure real gateway/internet latency, jitter, packet loss, DNS time, link state and a download sample.

        Every number comes from a live probe on this machine; a probe that cannot run is reported as unmeasured,
        never estimated. The download sample is one HTTPS stream from a public speed endpoint (bounded size/time),
        so it is a lower bound of the line speed, not an ISP certificate.
        """
        import ipaddress
        import json as _json

        def command(args, timeout=2.0, max_bytes=8192):
            try:
                return run_safe_argv(list(args), timeout_s=timeout, max_bytes=max_bytes, cancel_event=cancel_event)
            except (PolicyError, OSError) as exc:
                return {"exit_code": -1, "output": str(exc)}

        route = command(["/usr/bin/ip", "-j", "route", "show", "default"], timeout=1.5)
        gateway, dev = "", ""
        try:
            rows = _json.loads(route["output"] or "[]") if route["exit_code"] == 0 else []
            if rows:
                gateway = str(ipaddress.ip_address(rows[0].get("gateway", "")))
                dev = str(rows[0].get("dev") or "")
        except (ValueError, TypeError):
            pass
        if not re.fullmatch(r"[A-Za-z0-9_.:-]{1,15}", dev or "-"):
            dev = ""

        def ping(target):
            res = command(["/usr/bin/ping", "-n", "-q", "-c", "10", "-i", "0.2", "-W", "1", target], timeout=6.0)
            out = res["output"]
            m_loss = re.search(r"(\d+(?:\.\d+)?)% packet loss", out)
            m_rtt = re.search(r"= ([\d.]+)/([\d.]+)/([\d.]+)/([\d.]+) ms", out)
            m_tx = re.search(r"(\d+) (?:packets transmitted|paket iletildi), (\d+) (?:received|alındı)", out)
            if not m_loss or not m_tx:
                return {"target": target, "measured": False, "detail": out.strip()[-160:]}
            return {"target": target, "measured": True, "sent": int(m_tx[1]), "received": int(m_tx[2]),
                    "loss_pct": float(m_loss[1]),
                    "rtt_min_ms": float(m_rtt[1]) if m_rtt else None, "rtt_avg_ms": float(m_rtt[2]) if m_rtt else None,
                    "rtt_max_ms": float(m_rtt[3]) if m_rtt else None, "jitter_ms": float(m_rtt[4]) if m_rtt else None}

        def dns_time():
            t0 = time.monotonic()
            res = command(["/usr/bin/getent", "ahosts", "cloudflare.com"], timeout=3.0)
            return {"ok": res["exit_code"] == 0, "ms": round((time.monotonic() - t0) * 1000, 1)}

        def download_sample():
            res = command(["/usr/bin/curl", "-q", "--silent", "--show-error", "--output", "/dev/null",
                           "--max-time", "10", "--connect-timeout", "3", "--write-out",
                           "%{speed_download} %{size_download} %{time_total} %{http_code}",
                           "https://speed.cloudflare.com/__down?bytes=25000000"], timeout=12.0)
            parts = res["output"].split()
            if len(parts) >= 4 and parts[3] == "200" or (len(parts) >= 4 and float(parts[1] or 0) > 1_000_000):
                bps = float(parts[0])
                return {"measured": True, "mbps": round(bps * 8 / 1_000_000, 1), "bytes": int(float(parts[1])),
                        "seconds": round(float(parts[2]), 2), "source": "speed.cloudflare.com (tek HTTPS akışı)"}
            return {"measured": False, "detail": res["output"].strip()[-160:]}

        with ThreadPoolExecutor(max_workers=4) as pool:
            f_gw = pool.submit(ping, gateway) if gateway else None
            f_inet = pool.submit(ping, "1.1.1.1")
            f_dns = pool.submit(dns_time)
            gw = f_gw.result() if f_gw else {"measured": False, "detail": "ağ geçidi yok"}
            inet = f_inet.result()
            dns_res = f_dns.result()
        dl = download_sample() if download and not (cancel_event and cancel_event.is_set()) else {"measured": False, "detail": "istenmedi"}

        link: dict[str, Any] = {"device": dev}
        if dev:
            base = Path("/sys/class/net") / dev
            def _rd(name):
                try:
                    return (base / name).read_text().strip()
                except OSError:
                    return ""
            link.update(operstate=_rd("operstate"), speed_mbps=_rd("speed"), duplex=_rd("duplex"),
                        wireless=(base / "wireless").exists())
            for key in ("rx_errors", "tx_errors", "rx_dropped", "tx_dropped", "rx_crc_errors"):
                val = _rd(f"statistics/{key}")
                if val.isdigit():
                    link[key] = int(val)

        def fmt_ping(label, r):
            if not r.get("measured"):
                return f"• {label}: ölçülemedi ({r.get('detail') or 'yanıt yok'})"
            rtt = (f"ortalama {r['rtt_avg_ms']:.1f} ms (en az {r['rtt_min_ms']:.1f}, en çok {r['rtt_max_ms']:.1f}), "
                   f"oynama {r['jitter_ms']:.1f} ms") if r.get("rtt_avg_ms") is not None else "gecikme okunamadı"
            return f"• {label} ({r['target']}): {r['received']}/{r['sent']} yanıt, paket kaybı %{r['loss_pct']:g}, {rtt}"

        lines = [
            f"• Bağlantı: {dev or 'belirlenemedi'}"
            + (f" · {link.get('operstate')}" if link.get("operstate") else "")
            + (f" · {link.get('speed_mbps')} Mbps {link.get('duplex') or ''}".rstrip() if link.get("speed_mbps") not in ("", "-1", None) else "")
            + (" · kablosuz" if link.get("wireless") else ""),
            fmt_ping("Ağ geçidi", gw),
            fmt_ping("İnternet", inet),
            f"• DNS çözümleme süresi: {dns_res['ms']} ms" + ("" if dns_res["ok"] else " (çözümlenemedi)"),
            (f"• İndirme örneği: {dl['mbps']} Mbit/sn ({dl['bytes'] // 1_000_000} MB, {dl['seconds']} sn, {dl['source']})"
             if dl.get("measured") else f"• İndirme örneği: ölçülmedi ({dl.get('detail') or '-'})"),
        ]
        errs = {k: v for k, v in link.items() if k.endswith(("errors", "dropped")) and v}
        lines.append("• Arayüz hata sayaçları: " + (", ".join(f"{k}={v}" for k, v in errs.items()) if errs else "hata/düşürme yok"))
        return {"ok": True, "verified": True, "gateway": gw, "internet": inet, "dns": dns_res, "download": dl,
                "link": link, "measured_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"), "summary": "\n".join(lines)}

    def validate_config_file(
        self,
        path: str,
        *,
        required_keys: list[str] | None = None,
        expected_values: dict[str, str] | None = None,
        file_service=None,
    ) -> dict[str, Any]:
        """Read-only syntax & required-key validation for JSON, TOML, INI, or KEY=VALUE config files inside workspace."""
        import configparser
        import json as _json
        import tomllib
        if file_service is None:
            raise PolicyError("Dosya servisi bağlı değil.")
        target = file_service.resolve_safe_path(path, must_exist=True, allow_dir=False)
        raw_bytes = target.read_bytes()[:65536]
        if b"\x00" in raw_bytes:
            raise PolicyError("İkili (binary) dosya yapılandırma olarak doğrulanamaz.")
        abs_path = str(target)
        raw_text = raw_bytes.decode("utf-8", errors="replace")
        ext = Path(abs_path).suffix.lower()
        fmt = "kv"
        parsed_keys: dict[str, str] = {}
        syntax_errors: list[str] = []

        if ext == ".json":
            fmt = "json"
            try:
                obj = _json.loads(raw_text)
                if isinstance(obj, dict):
                    parsed_keys = {str(k): str(v) for k, v in obj.items()}
                else:
                    syntax_errors.append("JSON kök nesnesi sözlük (object) değil.")
            except ValueError as exc:
                syntax_errors.append(f"JSON sözdizimi hatası: {exc}")
        elif ext == ".toml":
            fmt = "toml"
            try:
                obj = tomllib.loads(raw_text)
                parsed_keys = {str(k): str(v) for k, v in obj.items()}
            except Exception as exc:
                syntax_errors.append(f"TOML sözdizimi hatası: {exc}")
        else:
            # INI or KEY=VALUE lines
            has_section = any(ln.strip().startswith("[") and ln.strip().endswith("]") for ln in raw_text.splitlines())
            if has_section:
                fmt = "ini"
                cp = configparser.ConfigParser(interpolation=None)
                cp.optionxform = str
                try:
                    cp.read_string(raw_text)
                    for sec in cp.sections():
                        for k, v in cp.items(sec):
                            parsed_keys[k] = v
                            parsed_keys[f"{sec}.{k}"] = v
                except configparser.Error as exc:
                    syntax_errors.append(f"INI sözdizimi hatası: {exc}")
            else:
                fmt = "kv"
                for lineno, ln in enumerate(raw_text.splitlines(), start=1):
                    s = ln.strip()
                    if not s or s.startswith("#") or s.startswith(";"):
                        continue
                    if "=" not in s:
                        syntax_errors.append(f"Satır {lineno}: '=' ayırıcısı eksik ({s[:60]})")
                        continue
                    k, v = s.split("=", 1)
                    k_clean = k.strip()
                    v_clean = v.strip()
                    if not k_clean:
                        syntax_errors.append(f"Satır {lineno}: boş anahtar adı.")
                    else:
                        parsed_keys[k_clean] = v_clean

        missing: list[str] = []
        empty_vals: list[str] = []
        for rk in (required_keys or []):
            key_s = str(rk).strip()
            if not key_s:
                continue
            if key_s not in parsed_keys:
                missing.append(key_s)
            elif not str(parsed_keys[key_s]).strip():
                empty_vals.append(key_s)

        mismatched_vals: list[str] = []
        if isinstance(expected_values, dict):
            for ek, ev in expected_values.items():
                k_s = str(ek).strip()
                if not k_s:
                    continue
                actual_v = parsed_keys.get(k_s)
                if actual_v is None:
                    mismatched_vals.append(f"{k_s} (eksik; beklenen: {ev})")
                elif str(actual_v).strip() != str(ev).strip():
                    mismatched_vals.append(f"{k_s}={actual_v} (beklenen: {ev})")

        valid = (not syntax_errors) and (not missing) and (not empty_vals) and (not mismatched_vals)
        lines = [
            f"Yapılandırma doğrulaması ({abs_path}, biçim: {fmt}): {'GEÇERLİ' if valid else 'HATALI/EKSİK'}",
            f"• Sözdizimi hataları: {', '.join(syntax_errors) if syntax_errors else 'Yok'}",
            f"• Tanımlı anahtarlar ({len(parsed_keys)}): {', '.join(list(parsed_keys.keys())[:15]) or 'Yok'}",
        ]
        if missing:
            lines.append(f"• Eksik zorunlu anahtarlar: {', '.join(missing)}")
        if empty_vals:
            lines.append(f"• Boş değerli anahtarlar: {', '.join(empty_vals)}")
        if mismatched_vals:
            lines.append(f"• Beklenen değer uyuşmazlıkları: {', '.join(mismatched_vals)}")
        lines.append("• Kapsam notu: Yalnızca yapılandırma sözdizimi ve anahtar/değerler denetlendi; uygulamanın fiilen çalışması ayrıca doğrulanmalıdır.")
        return {
            "ok": True,
            "verified": True,
            "valid": valid,
            "format": fmt,
            "absolute_path": abs_path,
            "keys": sorted(parsed_keys.keys()),
            "syntax_errors": syntax_errors,
            "missing_keys": missing,
            "empty_keys": empty_vals,
            "value_mismatches": mismatched_vals,
            "scope_note_tr": "Yalnızca statik yapılandırma doğrulaması yapıldı; çalışma zamanı davranışı ayrıca doğrulanmalıdır.",
            "summary": "\n".join(lines),
        }

    def verify_python_script(
        self, path: str, expected_sha256: str, *, file_service, root_override=None, cancel_event=None,
        imports=(), test_runs=1, virtual_display=False, support_files=(),
    ) -> dict[str, Any]:
        """Execute only the approved bytes in a fresh, resource-limited offline sandbox."""
        target = file_service.resolve_safe_path(path, must_exist=True, allow_dir=False, root_override=root_override)
        if target.suffix.casefold() != ".py":
            raise PolicyError("Yalıtılmış çalıştırma yalnız Python betikleri için desteklenir.")
        fd = os.open(target, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, "rb") as fp:
            if not stat.S_ISREG(os.fstat(fp.fileno()).st_mode):
                raise PolicyError("Doğrulanacak hedef normal bir dosya olmalı.")
            data = fp.read(128 * 1024 + 1)
        if len(data) > 128 * 1024 or hashlib.sha256(data).hexdigest() != expected_sha256:
            raise PolicyError("Betik onaylanan içerikle eşleşmiyor veya 128 KiB sınırını aşıyor.")
        with tempfile.TemporaryDirectory(prefix="jarvis-python-check-") as directory:
            if not 1 <= test_runs <= 2 or len(imports) > 12 or any(
                not isinstance(name, str) or not re.fullmatch(r"[a-zA-Z_][a-zA-Z_0-9]*(?:\.[a-zA-Z_][a-zA-Z_0-9]*)*", name)
                for name in imports
            ):
                raise PolicyError("Bağımlılık listesi veya tekrar sayısı geçersiz.")
            snapshot = Path(directory) / "input.py"
            snapshot.write_bytes(data)
            # Stage safe, read-only sibling workspace files (bounded depth/size; zero symlinks,
            # zero credential/secret files) so multi-file scripts using Path(__file__).parent
            # or sibling configs verify cleanly inside the offline Bubblewrap sandbox.
            staged_ws = Path(directory) / "ws"
            staged_ws.mkdir(mode=0o700)
            _SENSITIVE_NAME_TOKENS = (
                ".env", ".ssh", ".gnupg", ".aws", ".kube", ".codex", ".gemini",
                "secret", "token", "credential", "password", "auth.json", "keyring", "kwallet",
            )
            _SENSITIVE_EXTS = (".key", ".pem", ".p12", ".pfx", ".sqlite", ".sqlite3", ".db", ".kdbx")
            _SKIP_DIRS = {".git", ".venv", "venv", "__pycache__", "node_modules", ".dev", ".runtime", ".models", ".tools"}
            staged_bytes = 0
            staged_count = 0
            ws_parent = target.parent
            # Never walk ~ root (prevents staging hidden dotfiles like .bash_history, .netrc, .pgpass, .npmrc);
            # always skip ALL dot-prefixed hidden directories and files during sibling staging.
            home_real = Path.home().resolve()
            if ws_parent.resolve() != home_real:
                try:
                    for cur_root, dirnames, filenames in os.walk(ws_parent, followlinks=False):
                        cur_path = Path(cur_root)
                        rel_dir = cur_path.relative_to(ws_parent)
                        depth = len(rel_dir.parts)
                        dirnames[:] = [
                            d for d in sorted(dirnames)
                            if depth < 2
                            and not d.startswith(".")
                            and d not in _SKIP_DIRS
                            and not any(tok in d.casefold() for tok in _SENSITIVE_NAME_TOKENS)
                            and not (cur_path / d).is_symlink()
                        ]
                        for fname in sorted(filenames):
                            if staged_count >= 32 or staged_bytes >= 2 * 1024 * 1024:
                                break
                            if fname.startswith("."):
                                continue
                            low_f = fname.casefold()
                            if any(tok in low_f for tok in _SENSITIVE_NAME_TOKENS) or low_f.endswith(_SENSITIVE_EXTS):
                                continue
                            src_f = cur_path / fname
                            if src_f == target or src_f.is_symlink():
                                continue
                            try:
                                st = src_f.lstat()
                                if not stat.S_ISREG(st.st_mode) or st.st_size > 256 * 1024:
                                    continue
                                raw_f = src_f.read_bytes()
                                if staged_bytes + len(raw_f) > 2 * 1024 * 1024:
                                    continue
                                dst_f = staged_ws / rel_dir / fname
                                dst_f.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
                                dst_f.write_bytes(raw_f)
                                staged_bytes += len(raw_f)
                                staged_count += 1
                            except OSError:
                                continue
                except OSError:
                    pass
            # Always write the exact SHA-256-verified script bytes into staged_ws (zero TOCTOU).
            script_staged = staged_ws / target.name
            script_staged.write_bytes(data)
            sandbox_script = f"/workspace/{target.name}"
            support = Path(directory) / 'support'
            support.mkdir(mode=0o700)
            if len(support_files) > 4:
                raise PolicyError('En fazla dört yardımcı Python dosyası sınanabilir.')
            from .generated_app import GeneratedApplicationService
            for item in support_files:
                candidate = file_service.resolve_safe_path(item['path'], must_exist=True, allow_dir=False, root_override=root_override)
                if candidate.suffix.casefold() != '.py' or (support / candidate.name).exists():
                    raise PolicyError('Yardımcı dosyalar farklı adlarda Python kaynakları olmalı.')
                auxiliary = GeneratedApplicationService._read_bound(candidate, 128 * 1024)
                if hashlib.sha256(auxiliary).hexdigest() != item['expected_sha256']:
                    raise PolicyError('Yardımcı dosya belirtilen içerik kimliğiyle eşleşmiyor.')
                (support / candidate.name).write_bytes(auxiliary)
            entry = [sandbox_script]
            if support_files:
                entry = ['-c', f"import runpy, sys; sys.path.insert(0, '/app'); sys.path.insert(0, '/workspace'); runpy.run_path({sandbox_script!r}, run_name='__main__')"]
            scratch = Path(directory) / "state"
            scratch.mkdir(mode=0o700)
            sandbox = [
                "/usr/bin/bwrap", "--unshare-all", "--die-with-parent", "--new-session",
                "--clearenv", "--setenv", "PATH", "/usr/bin", "--setenv", "LANG", "C.UTF-8",
                "--ro-bind", "/usr", "/usr", "--symlink", "usr/lib", "/lib",
                "--symlink", "usr/lib", "/lib64", "--dev", "/dev",
                "--ro-bind", str(snapshot), "/input.py",
                "--ro-bind", str(staged_ws), "/workspace",
                "--bind", str(scratch), "/state",
                "--ro-bind", str(support), "/app",
            ]
            argv = sandbox + [
                "--setenv", "HOME", "/state", "--setenv", "XDG_DATA_HOME", "/state",
                "--setenv", "QT_QPA_PLATFORM", "offscreen", "--setenv", "TMPDIR", "/state", "--chdir", "/state",
                *_ISOLATED_PYTHON,
            ]
            if imports:
                probe = "import importlib,sys\nfor name in sys.argv[1:]:\n print(name, flush=True); importlib.import_module(name)"
                dependency = run_safe_argv(argv + ["-c", probe, *imports], timeout_s=5, max_bytes=4096, cancel_event=cancel_event)
                if dependency["exit_code"] != 0:
                    return {"ok": False, "verified": False, "stage": "dependencies",
                            "output": dependency["output"], "summary": "Yalıtılmış bağımlılık kontrolü başarısız. Betik çalıştırılmadı."}
            outputs = []
            if virtual_display:
                # Only the inner test process sees the private X socket. No
                # session credentials, Wayland socket, host D-Bus or host /tmp
                # are passed from the desktop.
                for binary in ('kwin_wayland', 'Xwayland', 'dbus-run-session', 'xkbcomp'):
                    if not Path('/usr/bin', binary).is_file():
                        return {"ok": False, "verified": False, "stage": "display",
                                "summary": f"Yalıtılmış X11 sınaması için {binary} bulunamadı."}
                gui_root = Path(directory) / 'display'
                gui_root.mkdir(mode=0o700)
                (gui_root / 'run').mkdir(mode=0o700)
                (gui_root / 'xkb').mkdir(mode=0o700)
                (gui_root / 'passwd').write_text(f'jarvis-test:x:{os.getuid()}:{os.getgid()}:Sandbox:/gui:/usr/bin/false\n')
                driver = gui_root / 'session'
                gui_python = ['--nproc=16:16' if arg == '--nproc=1:1' else arg for arg in _ISOLATED_PYTHON]
                driver.write_text(_VIRTUAL_PYTHON_SESSION.replace('__PYTHON__', repr(gui_python)).replace('__ENTRY__', repr(entry)))
                driver.chmod(0o500)
                receipt = Path(directory) / 'exit-status'
                receipt.touch(mode=0o600)
                argv = sandbox + [
                    '--symlink', 'usr/bin', '/bin', '--proc', '/proc', '--tmpfs', '/tmp',
                    '--bind', str(gui_root), '/gui', '--bind', str(receipt), '/receipt',
                    '--ro-bind', str(gui_root / 'passwd'), '/etc/passwd',
                    '--bind', str(gui_root / 'xkb'), '/var/lib/xkb',
                    '--setenv', 'HOME', '/gui', '--setenv', 'XDG_RUNTIME_DIR', '/gui/run',
                    '--setenv', 'XDG_CONFIG_HOME', '/gui/config', '--setenv', 'XDG_CACHE_HOME', '/gui/cache',
                    '--setenv', 'QT_QUICK_BACKEND', 'software', '--setenv', 'XKB_CONFIG_ROOT', '/usr/share/X11/xkb',
                    '/usr/bin/dbus-run-session', '--', '/usr/bin/kwin_wayland', '--virtual',
                    '--no-lockscreen', '--no-global-shortcuts', '--no-kactivities', '--exit-with-session', '/gui/session',
                ]
            for _ in range(test_runs):
                if virtual_display:
                    receipt.write_text('')
                    result = run_safe_argv(argv, timeout_s=11, max_bytes=4096, cancel_event=cancel_event)
                    raw = receipt.read_text()
                    if not re.fullmatch(r'-?\d{1,3}', raw):
                        return {"ok": False, "verified": False, "stage": "display", "output": result["output"],
                                "summary": "Yalıtılmış X11 oturumundan test sonucu alınamadı."}
                    result["exit_code"] = int(raw)
                else:
                    result = run_safe_argv(argv + entry, timeout_s=5, max_bytes=4096, cancel_event=cancel_event)
                outputs.append(result["output"])
                if result["exit_code"] != 0:
                    break
            result["output"] = "\n".join(outputs)
        code = result["exit_code"]
        output = result["output"].strip()
        return {
            "ok": code == 0, "verified": code == 0, "exit_code": code,
            "output": output, "output_truncated": result["truncated"], "test_runs": len(outputs),
            "virtual_display": bool(virtual_display),
            "summary": f"Yalıtılmış Python doğrulaması · Çıkış kodu {code}."
                       + (f"\n{output[:2000]}" if output else ""),
        }

    def _verify_gui_app(
        self,
        path: str,
        expected_sha256: str,
        *,
        file_service,
        root_override=None,
        support_files=(),
        cancel_event=None,
    ) -> dict[str, Any]:
        if file_service is None:
            raise PolicyError("Dosya servisi bağlı değil.")
        from .generated_app import GeneratedApplicationService
        svc = GeneratedApplicationService(Path(tempfile.gettempdir()) / "jarvis-gui-verify-unused", file_service)
        return svc.verify_gui_application(
            path,
            expected_sha256,
            root=root_override,
            support_files=support_files,
            cancel_event=cancel_event,
        )

    def check_script_syntax(self, path: str, *, file_service=None, root_override=None, cancel_event=None) -> dict[str, Any]:
        """Read-only static syntax verification for workspace .py, .sh, or .service files (ZERO arbitrary execution)."""
        if file_service is None:
            raise PolicyError("Dosya servisi bağlı değil.")
        target = file_service.resolve_safe_path(path, must_exist=True, allow_dir=False, root_override=root_override)
        ext = target.suffix.lower()
        if ext == ".py":
            import ast
            try:
                src = target.read_text(encoding="utf-8", errors="replace")
                ast.parse(src, filename=str(target))
                return {
                    "ok": True,
                    "verified": True,
                    "valid": True,
                    "language": "python",
                    "absolute_path": str(target),
                    "error": "",
                    "scope_note_tr": "Yalnızca statik Python sözdizimi (ast.parse) denetlendi; kod çalıştırılmadı ve çalışma zamanı davranışı doğrulanmadı.",
                    "summary": f"Python sözdizimi doğrulaması GEÇTİ ({target.name}, çalıştırılmadan `ast.parse` ile statik denetlendi; çalışma zamanı yürütülmedi).",
                }
            except (SyntaxError, IndentationError) as exc:
                kind_lbl = "Girinti hatası (IndentationError)" if isinstance(exc, IndentationError) else "Sözdizimi hatası (SyntaxError)"
                err_txt = f"{kind_lbl} satır {exc.lineno}, sütun {exc.offset}: {exc.msg}"
                return {
                    "ok": True,
                    "verified": True,
                    "valid": False,
                    "language": "python",
                    "absolute_path": str(target),
                    "error": err_txt[:400],
                    "scope_note_tr": "Yalnızca statik Python sözdizimi denetlendi; kod çalıştırılmadı.",
                    "summary": f"Python sözdizimi HATALI ({target.name}): {err_txt[:300]}",
                }
        if ext in (".sh", ".bash"):
            shell_bin = "/usr/bin/bash" if Path("/usr/bin/bash").is_file() else "/usr/bin/sh"
            res = run_safe_argv([shell_bin, "-n", "--", str(target)], timeout_s=4.0, cancel_event=cancel_event)
            valid = res["exit_code"] == 0
            return {
                "ok": True,
                "verified": True,
                "valid": valid,
                "language": "bash",
                "absolute_path": str(target),
                "error": "" if valid else res["output"][:400],
                "scope_note_tr": "Yalnızca statik kabuk sözdizimi (`-n`) denetlendi; betik çalıştırılmadı.",
                "summary": (
                    f"Kabuk betiği sözdizimi doğrulaması GEÇTİ ({target.name}, `{Path(shell_bin).name} -n`; çalıştırılmadı)."
                    if valid
                    else f"Kabuk betiği sözdizimi HATALI ({target.name}): {res['output'][:300]}"
                ),
            }
        if ext in (".service", ".timer"):
            res = run_safe_argv(["/usr/bin/systemd-analyze", "--user", "verify", str(target)], timeout_s=6.0, cancel_event=cancel_event)
            valid = res["exit_code"] == 0
            return {
                "ok": True,
                "verified": True,
                "valid": valid,
                "language": "systemd_unit",
                "absolute_path": str(target),
                "error": "" if valid else res["output"][:400],
                "summary": (
                    f"systemd birim sözdizimi doğrulaması GEÇTİ ({target.name})."
                    if valid
                    else f"systemd birim doğrulaması uyarı/hata verdi ({target.name}): {res['output'][:300]}"
                ),
            }
        raise PolicyError(f"Statik sözdizimi doğrulaması yalnızca .py, .sh/.bash ve .service/.timer dosyalarını destekler ({ext}).")

    def inspect_usb_state(
        self,
        *,
        device_filter: str = "",
        include_journal: bool = True,
        cancel_event=None,
    ) -> dict[str, Any]:
        """Read-only inspection of live USB sysfs power/runtime state and 7-day kernel USB/HID journal errors.

        Follows inspect-before-recommend troubleshooting: never modifies sysfs/udev settings and
        explicitly reports when devices are already healthy (e.g. power/control=on, runtime_status=active, 0 errors).
        """
        flt = str(device_filter or "").strip().casefold()
        usb_root = Path("/sys/bus/usb/devices")
        devices: list[dict[str, Any]] = []
        if usb_root.is_dir():
            for dev in sorted(usb_root.iterdir()):
                if cancel_event and cancel_event.is_set():
                    break
                vid_p = dev / "idVendor"
                pid_p = dev / "idProduct"
                if not (vid_p.is_file() and pid_p.is_file()):
                    continue
                try:
                    vid = vid_p.read_text(encoding="utf-8", errors="ignore").strip().lower()
                    pid = pid_p.read_text(encoding="utf-8", errors="ignore").strip().lower()
                except OSError:
                    continue
                usb_id = f"{vid}:{pid}"
                def _rd(rel: str) -> str:
                    try:
                        return (dev / rel).read_text(encoding="utf-8", errors="ignore").strip()
                    except OSError:
                        return ""
                mfg = _rd("manufacturer")[:80]
                prod = _rd("product")[:100]
                ctrl = _rd("power/control")
                delay = _rd("power/autosuspend_delay_ms")
                rstat = _rd("power/runtime_status")
                speed = _rd("speed")
                hay = f"{usb_id} {dev.name} {mfg} {prod}".casefold()
                if flt and flt not in hay:
                    continue
                devices.append({
                    "bus_path": dev.name,
                    "usb_id": usb_id,
                    "manufacturer": mfg,
                    "product": prod,
                    "speed_mbps": speed,
                    "power_control": ctrl,
                    "autosuspend_delay_ms": delay,
                    "runtime_status": rstat,
                    "autosuspend_disabled": ctrl == "on",
                })
                if len(devices) >= 40:
                    break

        journal_matches: list[str] = []
        journal_checked = False
        if include_journal and not (cancel_event and cancel_event.is_set()):
            jr = run_safe_argv(
                [
                    "/usr/bin/journalctl",
                    "-k",
                    "--since",
                    "7 days ago",
                    "-p",
                    "err..warning",
                    "-g",
                    "usb|xhci|hid",
                    "-n",
                    "40",
                    "--no-pager",
                    "-o",
                    "short-iso",
                ],
                timeout_s=5.0,
                cancel_event=cancel_event,
            )
            journal_checked = True
            if jr["exit_code"] == 0 and jr["output"].strip():
                for ln in jr["output"].splitlines():
                    s = ln.strip()
                    if not s or s.startswith("--"):
                        continue
                    if flt and flt not in s.casefold():
                        continue
                    journal_matches.append(s[:220])

        all_healthy = bool(devices) and all(
            d["power_control"] == "on" and d["runtime_status"] == "active" for d in devices
        ) and not journal_matches

        lines = [f"USB Canlı Durum İncelemesi (salt okunur, eşleşen aygıt: {len(devices)}):"]
        for d in devices[:15]:
            label = " ".join(p for p in (d["manufacturer"], d["product"]) if p) or d["bus_path"]
            lines.append(
                f"• {d['usb_id']} ({label}, port {d['bus_path']}): "
                f"power/control={d['power_control'] or '?'}, "
                f"autosuspend_delay_ms={d['autosuspend_delay_ms'] or '?'}, "
                f"runtime_status={d['runtime_status'] or '?'}"
                + (f", hız={d['speed_mbps']} Mb/s" if d["speed_mbps"] else "")
            )
        if journal_checked:
            lines.append(
                f"• Son 7 günlük çekirdek USB/HID hata günlüğü: "
                + (f"{len(journal_matches)} eşleşen kayıt bulundu." if journal_matches else "eşleşen USB/HID hatası yok.")
            )
        if all_healthy:
            lines.append("• Değerlendirme: İncelenen USB aygıtları zaten power/control=on ve runtime_status=active durumunda ve 7 günlük günlükte hata yok; gereksiz USB ayarı değişikliği önerilmez.")
        return {
            "ok": True,
            "verified": True,
            "filter": device_filter,
            "device_count": len(devices),
            "devices": devices,
            "journal_checked": journal_checked,
            "journal_error_count": len(journal_matches),
            "journal_errors": journal_matches[:15],
            "all_healthy": all_healthy,
            "recommended_changes": [] if all_healthy else None,
            "summary": "\n".join(lines),
        }

    def diagnose_hardware_audio_gpu(self, *, cancel_event=None) -> dict[str, Any]:
        """Parallel read-only GPU identity, device-specific thermal thresholds, 7-day warning..emerg AMDGPU/DRM/KWin journal evidence, audio, ports, and disks."""
        from ..system_info import collect_hardware_and_system_inventory, read_hwmon_thermal_sensors

        def _probe_lspci() -> str:
            if not Path("/usr/bin/lspci").is_file():
                return ""
            r = run_safe_argv(["/usr/bin/lspci", "-k"], timeout_s=4.0, cancel_event=cancel_event)
            if r["exit_code"] != 0:
                return ""
            lines = r["output"].splitlines()
            kept: list[str] = []
            for idx, ln in enumerate(lines):
                if any(k in ln for k in ("VGA", "3D controller", "Display controller", "Audio device")):
                    kept.extend(lines[idx : idx + 4])
            return "\n".join(kept)[:1800]

        def _probe_wpctl() -> str:
            if not Path("/usr/bin/wpctl").is_file():
                return ""
            r = run_safe_argv(["/usr/bin/wpctl", "status"], timeout_s=4.0, cancel_event=cancel_event)
            return r["output"][:1800] if r["exit_code"] == 0 else ""

        def _probe_ports_disks() -> tuple[str, str]:
            ports = ""
            disks = ""
            if Path("/usr/bin/ss").is_file():
                rt = run_safe_argv(["/usr/bin/ss", "-tlpn"], timeout_s=4.0, cancel_event=cancel_event)
                ru = run_safe_argv(["/usr/bin/ss", "-ulpn"], timeout_s=4.0, cancel_event=cancel_event)
                tcp_lines = rt["output"].splitlines()[:18] if rt["exit_code"] == 0 else []
                udp_lines = ru["output"].splitlines()[:18] if ru["exit_code"] == 0 else []
                ports = (
                    "TCP dinleyenler:\n" + ("\n".join(tcp_lines) or "yok")
                    + "\nUDP dinleyenler:\n" + ("\n".join(udp_lines) or "yok")
                )[:2200]
            if Path("/usr/bin/lsblk").is_file():
                r = run_safe_argv(["/usr/bin/lsblk", "-o", "NAME,SIZE,FSTYPE,MOUNTPOINT"], timeout_s=4.0, cancel_event=cancel_event)
                if r["exit_code"] == 0:
                    disks = "\n".join(r["output"].splitlines()[:25])[:1400]
            return ports, disks

        def _probe_hw_and_thermal() -> tuple[dict[str, Any], list[dict[str, Any]]]:
            hw_data: dict[str, Any] = {}
            try:
                hw_data = collect_hardware_and_system_inventory(include_usb=True, include_audio=True, include_network=False, include_services=False)
            except Exception:
                hw_data = {}
            try:
                thermals = read_hwmon_thermal_sensors()
            except Exception:
                thermals = []
            return hw_data, thermals

        def _probe_gpu_journal() -> dict[str, Any]:
            """Inspect BOTH kernel (-k) and compositor (kwin_wayland) logs at warning..emerg across 7 days."""
            evidence: dict[str, Any] = {
                "severity_range": "warning..emerg",
                "window": "7 days ago",
                "boots_checked": self._cached_boot_count(cancel_event=cancel_event),
                "kernel_gpu_events": [],
                "compositor_gpu_events": [],
                "benign_compositor_filtered": 0,
                "missing_evidence": [],
            }
            if not Path("/usr/bin/journalctl").is_file():
                evidence["missing_evidence"].append("journalctl ikilisi bulunamadığı için GPU/KWin günlük geçmişi doğrulanamadı.")
                return evidence

            # 1) Kernel GPU/DRM warning..emerg across 7 days
            k_res = run_safe_argv(
                [
                    "/usr/bin/journalctl", "--no-pager", "-q", "-o", "short-iso", "-r",
                    "--since", "7 days ago", "-k", "-p", "warning..emerg",
                    "--grep", "amdgpu|\\[drm\\]|drm:|radeon|nouveau|nvidia|i915|xe|gpu|vram|ring|modeset|reg_wait",
                    "--case-sensitive=false", "-n", "120",
                ],
                timeout_s=6.0,
                max_bytes=131072,
                cancel_event=cancel_event,
            )
            if k_res["exit_code"] not in (0, 1):
                evidence["missing_evidence"].append(f"Çekirdek GPU/DRM günlüğü okunamadı (çıkış={k_res['exit_code']}).")
            else:
                k_lines = [ln.strip()[:360] for ln in k_res["output"].splitlines() if ln.strip() and "-- No entries --" not in ln]
                k_lines.reverse()
                evidence["kernel_gpu_events"] = k_lines[-20:]

            # 2) KWin / Wayland compositor warning..emerg across 7 days (filter known benign window-mask chatter)
            w_res = run_safe_argv(
                [
                    "/usr/bin/journalctl", "--no-pager", "-q", "-o", "short-iso", "-r",
                    "--since", "7 days ago", "-p", "warning..emerg",
                    "--grep", "kwin_wayland|kwin_core|drm|atomic commit|modeset|swapchain|pageflip|gbm|egl|vulkan|amdgpu",
                    "--case-sensitive=false", "-n", "200",
                ],
                timeout_s=6.0,
                max_bytes=131072,
                cancel_event=cancel_event,
            )
            if w_res["exit_code"] not in (0, 1):
                evidence["missing_evidence"].append(f"KWin/Wayland grafik günlüğü okunamadı (çıkış={w_res['exit_code']}).")
            else:
                raw_w = [ln.strip()[:360] for ln in w_res["output"].splitlines() if ln.strip() and "-- No entries --" not in ln]
                benign = 0
                meaningful: list[str] = []
                seen_norm: dict[str, int] = {}
                order: list[tuple[str, str]] = []
                for ln in reversed(raw_w):
                    low = ln.lower()
                    if "this plugin does not support setting window masks" in low or "input method is trying to show itself" in low:
                        benign += 1
                        continue
                    if not any(t in low for t in ("kwin", "amdgpu", "[drm]", "drm", "modeset", "atomic commit", "swapchain", "pageflip", "egl", "gbm", "vulkan", "reg_wait", "gpu")):
                        continue
                    norm = re.sub(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}[^\s]*\s+\S+\s+", "", ln)
                    norm = re.sub(r"\[\d+\]:", "[PID]:", norm)
                    if norm in seen_norm:
                        seen_norm[norm] += 1
                    else:
                        seen_norm[norm] = 1
                        order.append((ln, norm))
                for ln, norm in order[-20:]:
                    cnt = seen_norm[norm]
                    meaningful.append(f"{ln} [×{cnt} tekrar]" if cnt > 1 else ln)
                evidence["compositor_gpu_events"] = meaningful
                evidence["benign_compositor_filtered"] = benign
            return evidence

        with ThreadPoolExecutor(max_workers=4) as pool:
            f_lspci = pool.submit(_probe_lspci)
            f_wpctl = pool.submit(_probe_wpctl)
            f_pd = pool.submit(_probe_ports_disks)
            f_hw = pool.submit(_probe_hw_and_thermal)
            f_jrn = pool.submit(_probe_gpu_journal)
            gpu_out = f_lspci.result()
            audio_out = f_wpctl.result()
            ports_out, disks_out = f_pd.result()
            hw, thermal_sensors = f_hw.result()
            gpu_journal = f_jrn.result()

        alsa_cards = list((hw.get("audio") or {}).get("cards") or [])
        usb_drivers = list((hw.get("usb") or {}).get("driver_tree") or [])
        gpus_resolved = list((hw.get("gpus") or {}).get("devices") or [])

        gpu_identity_lines: list[str] = []
        for g in gpus_resolved:
            exact = g.get("exact_model") or ""
            pci_nm = g.get("name") or "?"
            label = f"{exact} (PCI: {pci_nm})" if exact and exact.lower() not in pci_nm.lower() else (exact or pci_nm)
            extra = []
            if g.get("driver"):
                extra.append(f"çekirdek={g['driver']}")
            if g.get("vulkan_driver"):
                extra.append(f"Vulkan={g['vulkan_driver']}")
            if g.get("driver_version"):
                extra.append(g["driver_version"])
            if g.get("vram_total_gib") is not None:
                extra.append(f"VRAM={g['vram_total_gib']} GiB")
            if g.get("model_source"):
                extra.append(f"kaynak={g['model_source']}")
            gpu_identity_lines.append(f"  - {label}" + (f" · {', '.join(extra)}" if extra else ""))

        thermal_lines: list[str] = []
        for s in thermal_sensors:
            thr_bits = []
            if s.get("max_c") is not None:
                thr_bits.append(f"maks={s['max_c']} °C")
            if s.get("crit_c") is not None:
                thr_bits.append(f"kritik={s['crit_c']} °C")
            if s.get("emergency_c") is not None:
                thr_bits.append(f"acil={s['emergency_c']} °C")
            thr_txt = ", ".join(thr_bits) if thr_bits else f"eşik={s.get('threshold_source')} ({s.get('uncertainty') or 'belirsiz'})"
            thermal_lines.append(f"  - {s['chip']}/{s['label']}: {s['temp_c']} °C ({thr_txt})")

        k_ev = list(gpu_journal.get("kernel_gpu_events") or [])
        w_ev = list(gpu_journal.get("compositor_gpu_events") or [])
        missing_ev = list(gpu_journal.get("missing_evidence") or [])
        jrn_lines = [
            f"  Kapsam: aralık={gpu_journal['window']} · öncelik={gpu_journal['severity_range']} · incelenen_açılış={gpu_journal['boots_checked']}",
            f"  Çekirdek AMDGPU/DRM uyarı+hata ({len(k_ev)} kayıt):" + ("" if k_ev else " eşleşen kayıt yok"),
        ]
        for ln in k_ev[-10:]:
            jrn_lines.append(f"    * {ln}")
        jrn_lines.append(
            f"  KWin/Wayland grafik uyarı+hata ({len(w_ev)} tekil kayıt · {gpu_journal.get('benign_compositor_filtered', 0)} sıradan pencere maskesi/IME iletisi ayrıldı):"
            + ("" if w_ev else " eşleşen kayıt yok")
        )
        for ln in w_ev[-10:]:
            jrn_lines.append(f"    * {ln}")
        if missing_ev:
            jrn_lines.append("  Eksik/okunamayan kanıt (arıza yokluğu kanıtı değildir): " + " ; ".join(missing_ev))

        alsa_txt = (
            "\n".join(
                f"  - {c.get('card', '?')}: {c.get('description') or c.get('id') or '?'} · çekirdek sürücüsü={c.get('driver') or 'bilinmiyor'} · veri yolu={c.get('bus') or '?'}"
                for c in alsa_cards[:10]
            )
            if alsa_cards
            else "okunamadı"
        )
        usb_drv_txt = "\n".join(f"  - {ln}" for ln in usb_drivers[:12]) if usb_drivers else "okunamadı"

        summary = (
            "Donanım, kesin GPU kimliği, cihaz termal eşikleri, 7 günlük AMDGPU/DRM/KWin uyarı+hata günlüğü, ses, portlar ve disk durumu (salt okunur):\n"
            f"• Kesin GPU Kimliği ve Sürücü (Vulkan/OpenGL + lspci + DRM):\n" + ("\n".join(gpu_identity_lines) if gpu_identity_lines else (gpu_out or "okunamadı")) + "\n"
            f"• Termal Sensörler ve Cihaza Özel Donanım Eşikleri (/sys/class/hwmon):\n" + ("\n".join(thermal_lines) if thermal_lines else "okunamadı") + "\n"
            f"• GPU / DRM / KWin Günlük Kanıtları (warning..emerg · 7 gün):\n" + "\n".join(jrn_lines) + "\n"
            f"• ALSA Ses Kartları ve Bağlı Çekirdek Sürücüleri:\n{alsa_txt}\n"
            f"• USB Arayüz Sürücü Bağlamaları (lsusb -t):\n{usb_drv_txt}\n"
            f"• PipeWire / WirePlumber (wpctl status):\n{audio_out[:700] or 'okunamadı'}\n"
            f"• Dinleyen Portlar (ss -tulpn):\n{ports_out[:600] or 'okunamadı'}\n"
            f"• Blok Diskler (lsblk):\n{disks_out[:500] or 'okunamadı'}"
        )
        return {
            "ok": True,
            "verified": True,
            "gpu_devices": gpus_resolved,
            "gpu_audio_drivers": gpu_out,
            "thermal_sensors": thermal_sensors,
            "gpu_journal": gpu_journal,
            "alsa_cards": alsa_cards,
            "usb_driver_bindings": usb_drivers,
            "pipewire_status": audio_out,
            "listening_ports": ports_out,
            "block_devices": disks_out,
            "summary": summary,
        }

    def inspect_storage_health(self, *, cancel_event=None) -> dict[str, Any]:
        """Unprivileged storage device health & SMART telemetry via UDisks2 D-Bus and sysfs (no serials, no root escalation)."""
        if cancel_event and cancel_event.is_set():
            return {"ok": False, "verified": False, "error": "Depolama sağlığı denetimi iptal edildi."}
        from datetime import datetime
        from ..ssd_health import evaluate_ssd_device
        from ..system_info import collect_storage_health

        data = collect_storage_health()
        drives = list(data.get("drives") or [])
        sources = ["UDisks2 D-Bus" if data.get("udisksctl_available") else "sysfs", "sysfs hwmon"]
        lines = [f"Depolama Sağlığı ve SMART Denetimi (ayrıcalıksız · {', '.join(sources)}):"]
        spoken_parts: list[str] = []
        if not drives:
            lines.append("• SSD Sağlık Durumu: Doğrulanamadı (depolama aygıtı okunamadı).")
            spoken_parts.append("SSD sağlığı: Doğrulanamadı. Depolama aygıtı bilgisi okunamadı.")
        for d in drives:
            ev = evaluate_ssd_device(d)
            d["ssd_health"] = ev
            spoken_parts.append(ev["spoken_tr"])
            iface = str(d.get("interface") or d.get("transport") or "?")
            fw = str(d.get("firmware_revision") or d.get("firmware") or "")
            head = f"• {d.get('model') or 'Bilinmeyen Disk'} ({iface}"
            if d.get("size_gib"):
                head += f", {d['size_gib']} GiB"
            if fw:
                head += f", firmware: {fw}"
            if d.get("nvme_revision"):
                head += f", NVMe {d['nvme_revision']}"
            head += ")"
            lines.append(head)
            lines.append(f"  {ev['noun_tr']} Sağlık Durumu: {ev['status_tr']}" + (f" ({'; '.join(ev['reasons_tr'])})" if ev["reasons_tr"] and ev["status_tr"] != "Sağlıklı" else ""))
            if d.get("smart_available"):
                metrics: list[str] = []
                if d.get("kind") == "emmc":
                    metrics += [ev["wear_text_tr"], f"Yedek blok: {ev['metrics'].get('spare_tr') or 'bildirilmiyor'}"]
                if d.get("wear_percentage_used") is not None:
                    metrics.append(f"Tahmini aşınma: %{d['wear_percentage_used']}")
                if d.get("available_spare_pct") is not None:
                    thr_s = f" (eşik %{d['available_spare_threshold_pct']})" if d.get("available_spare_threshold_pct") is not None else ""
                    metrics.append(f"Yedek blok: %{d['available_spare_pct']}{thr_s}")
                if d.get("media_errors") is not None:
                    metrics.append(f"Medya hatası: {d['media_errors']}")
                if d.get("num_err_log_entries") is not None:
                    metrics.append(f"Hata günlüğü: {d['num_err_log_entries']}")
                if d.get("temperature_c") is not None:
                    metrics.append(f"Sıcaklık: {d['temperature_c']} °C")
                if d.get("power_on_hours") is not None:
                    metrics.append(f"Çalışma süresi: {d['power_on_hours']} saat")
                if d.get("total_data_written_tb") is not None:
                    metrics.append(f"Toplam yazım: {d['total_data_written_tb']:.2f} TB")
                if d.get("unsafe_shutdowns") is not None:
                    metrics.append(f"Beklenmedik kapanma: {d['unsafe_shutdowns']}")
                if d.get("critical_warning") is not None:
                    cw = d["critical_warning"]
                    metrics.append(f"Kritik uyarı: {'Yok (temiz)' if cw in ('', 'none', '0') else cw}")
                if d.get("selftest_status"):
                    metrics.append(f"Kendi kendine test (self-test): {d['selftest_status']}")
                if d.get("smart_failing") is not None:
                    metrics.append(f"ATA SMART arıza bayrağı: {'EVET (ARIZA RİSKİ)' if d['smart_failing'] else 'Hayır'}")
                if d.get("bad_sectors") is not None:
                    metrics.append(f"Bozuk sektör: {d['bad_sectors']}")
                if d.get("smart_updated_epoch"):
                    ts_iso = datetime.fromtimestamp(int(d["smart_updated_epoch"]), TURKEY_TZ).isoformat(timespec="seconds")
                    fresh_s = "güncel" if ev["fresh"] else "eski"
                    metrics.append(f"Son SMART okuma: {ts_iso} ({fresh_s})")
                lines.append("  Doğrulanmış SMART metrikleri: " + (" · ".join(metrics) or "temel SMART etkin"))
            elif d.get("kind") in ("emmc", "sd"):
                lines.append(f"  {d.get('uncertainty')}")
            else:
                lines.append("  SMART durumu: Doğrulanamadı (ayrıcalıksız UDisks2 üzerinden SMART verisi alınamadı).")
            unavail = list(d.get("unavailable_privileged_fields") or [])
            if unavail:
                lines.append(
                    "  Ayrıcalıksız okunamayan ayrıntılı SMART sayaçları (root + smartctl/nvme-cli gerekir): "
                    + ", ".join(unavail)
                )
        privileged_needed = any(bool(d.get("unavailable_privileged_fields")) for d in drives) or not drives
        if privileged_needed:
            lines.append(
                "• Ayrıntılı SMART yolu: Tahmini aşınma (%), yedek blok (%), medya hataları ve yazılan veri (TBW) için "
                "Root modunda doğrudan salt okunur `system.privileged_hardware_info(target=\"smart_nvme\")` (Polkit yetkili smartctl) çağrılabilir."
            )
        lines.append(
            "• Not: Boş disk alanı disk sağlığının göstergesi değildir; yalnızca yukarıdaki doğrulanmış ve güncel SMART/sıcaklık verileri sağlığı yansıtır. "
            + str(data.get("privacy_note") or "")
        )
        return {
            "ok": True,
            "verified": True,
            "drives": drives,
            "sources": sources,
            "privileged_smart_needed": privileged_needed,
            "privileged_smart_tool": "system.privileged_hardware_info" if privileged_needed else "",
            "privileged_smart_target": "smart_nvme" if privileged_needed else "",
            "privacy_note": data.get("privacy_note", ""),
            "spoken_text": " ".join(p for p in spoken_parts if p),
            "summary": "\n".join(lines),
        }

    def inspect_app_storage_usage(
        self,
        app: str = "",
        *,
        include_subdirectories: bool = True,
        cancel_event=None,
    ) -> dict[str, Any]:
        """General, metadata-only (`os.scandir`/`lstat`, ZERO file content reads) disk usage calculator for applications and non-sensitive user directories."""
        import time

        if cancel_event and cancel_event.is_set():
            return {"ok": False, "verified": False, "error": "Uygulama disk boyutu incelemesi iptal edildi."}

        SENSITIVE_SEGMENTS = frozenset({
            ".ssh", ".gnupg", ".pki", ".aws", ".kube", ".codex", ".gemini",
            ".netrc", ".password-store", "keyrings", "kwalletd", "secretservice",
            "gnupg", "ssh", "private", "credentials", "secrets",
        })
        SENSITIVE_FILES = frozenset({
            "login data", "cookies", "local state", "key4.db", "logins.json",
            "shadow", "gshadow", "sudoers", "id_rsa", "id_ed25519", "auth.json",
        })

        def _is_sensitive_path(p: Path) -> bool:
            try:
                parts = [seg.casefold() for seg in p.parts]
            except Exception:
                return True
            if any(seg in SENSITIVE_SEGMENTS for seg in parts):
                return True
            if p.name.casefold() in SENSITIVE_FILES:
                return True
            s = str(p)
            if s.startswith(("/etc/shadow", "/etc/gshadow", "/etc/sudoers", "/root", "/proc", "/sys", "/dev")):
                return True
            return False

        def _fmt_bytes(nbytes: int) -> str:
            if nbytes >= 1024 ** 3:
                return f"{nbytes / (1024 ** 3):.2f} GiB"
            if nbytes >= 1024 ** 2:
                return f"{nbytes / (1024 ** 2):.1f} MiB"
            if nbytes >= 1024:
                return f"{nbytes / 1024:.1f} KiB"
            return f"{nbytes} B"

        home = Path.home()
        raw_app = str(app or "").strip()
        if len(raw_app) > 80:
            raise PolicyError("Uygulama adı en fazla 80 karakter olabilir.")
        clean_token = re.sub(r"[^A-Za-z0-9._+\- ]+", "", raw_app).strip()
        if raw_app and not clean_token:
            raise PolicyError("Geçersiz uygulama veya klasör sorgusu.")
        query_low = clean_token.casefold()
        if query_low and any(
            seg == query_low or query_low in seg or seg in query_low
            for seg in (".ssh", "ssh", ".gnupg", "gnupg", ".aws", ".kube", ".codex", ".gemini", "keyring", "kwallet", "shadow", "sudoers", "password", "secret", "credential")
        ):
            raise PolicyError("Güvenlik politikası gereği kimlik bilgisi/anahtar/gizli dizinler taranamaz.")

        def _redact_home(p: Path) -> str:
            try:
                rel = p.relative_to(home)
                return f"~/{rel.as_posix()}"
            except ValueError:
                return str(p)

        # Bounded metadata-only directory size walker (follow_symlinks=False, NEVER opens or reads files!)
        deadline = time.monotonic() + 7.5
        max_entries = 250_000
        seen_inodes: set[tuple[int, int]] = set()
        budget = {"entries": 0, "truncated": False, "permission_skips": 0}

        def _dir_size_metadata_only(root_dir: Path) -> tuple[int, int, dict[str, int]]:
            total_b = 0
            file_cnt = 0
            sub_bytes: dict[str, int] = {}
            stack: list[tuple[Path, str]] = [(root_dir, "")]
            while stack:
                if cancel_event and cancel_event.is_set():
                    budget["truncated"] = True
                    break
                if time.monotonic() > deadline or budget["entries"] >= max_entries:
                    budget["truncated"] = True
                    break
                cur, top_sub = stack.pop()
                if _is_sensitive_path(cur):
                    continue
                try:
                    with os.scandir(cur) as it:
                        for entry in it:
                            budget["entries"] += 1
                            if budget["entries"] >= max_entries or time.monotonic() > deadline:
                                budget["truncated"] = True
                                break
                            name_low = entry.name.casefold()
                            if name_low in SENSITIVE_SEGMENTS or name_low in SENSITIVE_FILES:
                                continue
                            try:
                                st = entry.stat(follow_symlinks=False)
                            except OSError:
                                budget["permission_skips"] += 1
                                continue
                            if entry.is_symlink():
                                continue
                            if entry.is_dir(follow_symlinks=False):
                                child_bucket = top_sub or entry.name
                                stack.append((Path(entry.path), child_bucket))
                            else:
                                key = (st.st_dev, st.st_ino)
                                if key not in seen_inodes:
                                    seen_inodes.add(key)
                                    sz = int(st.st_size)
                                    total_b += sz
                                    file_cnt += 1
                                    if top_sub:
                                        sub_bytes[top_sub] = sub_bytes.get(top_sub, 0) + sz
                except PermissionError:
                    budget["permission_skips"] += 1
                except OSError:
                    continue
            return total_b, file_cnt, sub_bytes

        candidates: list[tuple[str, Path]] = []
        if query_low:
            # General Linux XDG + Flatpak + legacy dotdir + ~/Games + /opt discovery
            search_roots: list[tuple[str, Path]] = [
                ("Kullanıcı verisi (~/.local/share)", home / ".local" / "share"),
                ("Yapılandırma (~/.config)", home / ".config"),
                ("Önbellek (~/.cache)", home / ".cache"),
                ("Flatpak kullanıcı verisi (~/.var/app)", home / ".var" / "app"),
                ("Oyunlar/Medya (~/Games)", home / "Games"),
                ("Sistem /opt", Path("/opt")),
                ("Flatpak sistem (/var/lib/flatpak/app)", Path("/var/lib/flatpak/app")),
            ]
            # Normalize variants (e.g. "brave browser" -> ["brave browser", "brave"])
            terms = [query_low]
            if " " in query_low:
                first_w = query_low.split()[0]
                if len(first_w) >= 3:
                    terms.append(first_w)
            compact = query_low.replace(" ", "").replace("-", "").replace("_", "")
            if compact and compact not in terms:
                terms.append(compact)

            def _matches_name(name: str) -> bool:
                nl = name.casefold()
                nc = nl.replace(" ", "").replace("-", "").replace("_", "").lstrip(".")
                return any(t == nl or t == nc or (len(t) >= 3 and (t in nl or t in nc)) for t in terms)

            for cat_label, base in search_roots:
                if not base.is_dir():
                    continue
                try:
                    with os.scandir(base) as it:
                        for entry in it:
                            if not _matches_name(entry.name):
                                continue
                            p = Path(entry.path)
                            # Allow resolving a top-level symlink ONLY if its resolved target is safe and inside home or /opt or /var/lib/flatpak
                            target = p.resolve() if entry.is_symlink() else p
                            if _is_sensitive_path(target) or not target.is_dir():
                                continue
                            candidates.append((cat_label, target))
                except OSError:
                    continue

            # Legacy top-level dotdirs directly under ~ (e.g. ~/.steam, ~/.mozilla, ~/.wine)
            try:
                with os.scandir(home) as it:
                    for entry in it:
                        if not entry.name.startswith("."):
                            continue
                        if not _matches_name(entry.name.lstrip(".")):
                            continue
                        p = Path(entry.path)
                        target = p.resolve() if entry.is_symlink() else p
                        if _is_sensitive_path(target) or not target.is_dir():
                            continue
                        candidates.append(("Kullanıcı ana dizin klasörü (~)", target))
            except OSError:
                pass
        else:
            # General overview of top non-sensitive XDG user data & cache entries
            for cat_label, base in (
                ("Kullanıcı verisi (~/.local/share)", home / ".local" / "share"),
                ("Önbellek (~/.cache)", home / ".cache"),
                ("Flatpak kullanıcı verisi (~/.var/app)", home / ".var" / "app"),
            ):
                if not base.is_dir():
                    continue
                try:
                    with os.scandir(base) as it:
                        for entry in it:
                            if entry.is_symlink() or not entry.is_dir(follow_symlinks=False):
                                continue
                            p = Path(entry.path)
                            if _is_sensitive_path(p):
                                continue
                            candidates.append((cat_label, p))
                except OSError:
                    continue

        # Deduplicate resolved paths and drop nested subdirectories already covered by a parent candidate
        unique_paths: dict[str, tuple[str, Path]] = {}
        for cat_label, path_obj in candidates:
            try:
                real = str(path_obj.resolve())
            except OSError:
                continue
            if _is_sensitive_path(Path(real)):
                continue
            if real not in unique_paths:
                unique_paths[real] = (cat_label, Path(real))

        sorted_reals = sorted(unique_paths.keys(), key=len)
        kept_candidates: list[tuple[str, Path]] = []
        kept_reals: list[str] = []
        for real in sorted_reals:
            if any(real.startswith(parent + os.sep) for parent in kept_reals):
                continue
            kept_reals.append(real)
            kept_candidates.append(unique_paths[real])

        # Cap overview scan to top 30 dirs so it stays snappy
        if not query_low:
            kept_candidates = kept_candidates[:30]

        locations: list[dict[str, Any]] = []
        total_user_bytes = 0
        for cat_label, dpath in kept_candidates:
            if time.monotonic() > deadline or budget["entries"] >= max_entries:
                budget["truncated"] = True
                break
            b_sz, f_cnt, sub_bytes = _dir_size_metadata_only(dpath)
            sub_breakdown: list[dict[str, Any]] = []
            if include_subdirectories and query_low and sub_bytes:
                top_subs = sorted(sub_bytes.items(), key=lambda x: x[1], reverse=True)[:6]
                sub_breakdown = [
                    {"name": nm, "bytes": sb, "human": _fmt_bytes(sb)}
                    for nm, sb in top_subs
                    if sb > 0
                ]
            total_user_bytes += b_sz
            locations.append({
                "category": cat_label,
                "path": _redact_home(dpath),
                "bytes": b_sz,
                "human": _fmt_bytes(b_sz),
                "file_count": f_cnt,
                "top_subdirectories": sub_breakdown,
            })

        locations.sort(key=lambda r: r["bytes"], reverse=True)
        if not query_low:
            locations = locations[:12]

        # Also check pacman installed package size for the requested app (metadata-only `pacman -Qi`)
        pacman_pkgs: list[dict[str, Any]] = []
        pacman_total_bytes = 0
        if query_low and Path("/usr/bin/pacman").is_file():
            q_res = run_safe_argv(["/usr/bin/pacman", "-Qq"], timeout_s=4.0, cancel_event=cancel_event)
            if q_res["exit_code"] == 0:
                matched_pkgs = [
                    ln.strip() for ln in q_res["output"].splitlines()
                    if ln.strip() and (ln.strip().casefold() == query_low or query_low in ln.strip().casefold())
                ][:8]
                if matched_pkgs:
                    qi = run_safe_argv(["/usr/bin/pacman", "-Qi"] + matched_pkgs, timeout_s=4.0, cancel_event=cancel_event)
                    if qi["exit_code"] == 0:
                        cur_name = ""
                        for ln in qi["output"].splitlines():
                            if ln.startswith("Name"):
                                cur_name = ln.split(":", 1)[1].strip()
                            elif ln.startswith("Installed Size") and cur_name:
                                raw_sz = ln.split(":", 1)[1].strip()
                                m_sz = re.match(r"([\d.]+)\s*(B|KiB|MiB|GiB)", raw_sz)
                                mult = {"B": 1, "KiB": 1024, "MiB": 1024 ** 2, "GiB": 1024 ** 3}
                                pb = int(float(m_sz.group(1)) * mult[m_sz.group(2)]) if m_sz else 0
                                pacman_total_bytes += pb
                                pacman_pkgs.append({"package": cur_name, "installed_size": raw_sz, "bytes": pb})
                                cur_name = ""

        # Steam records each game's size itself; a directory total cannot tell the games apart.
        steam_games: list[dict[str, Any]] = []
        if query_low:
            try:
                from ..actions.steam import SteamLibrary
                found = {g["appid"]: g for g in SteamLibrary().discover()}.values()
                steam_games = sorted(
                    ({"name": g["name"], "bytes": g["size_bytes"], "human": _fmt_bytes(g["size_bytes"]),
                      "support_component": bool(re.match(r"(?i)(?:proton\b|steam linux runtime|steamworks common)", g["name"]))}
                     for g in found if "steam" in query_low or query_low in g["name"].casefold()),
                    key=lambda g: g["bytes"], reverse=True)
            except (OSError, ValueError):
                steam_games = []

        grand_total_bytes = total_user_bytes + pacman_total_bytes
        title_lbl = f"'{clean_token}' için" if clean_token else "Kullanıcı uygulama verileri için"
        lines = [
            f"Metadata-Only Uygulama Depolama Analizi ({title_lbl} · dosya içeriği okunmadı, hassas dizinler hariç):"
        ]
        if locations:
            for loc in locations[:10]:
                lines.append(f"• {loc['path']} ({loc['category']}): {loc['human']} ({loc['file_count']} dosya)")
                if loc["top_subdirectories"]:
                    sub_str = ", ".join(f"{s['name']} {s['human']}" for s in loc["top_subdirectories"][:5])
                    lines.append(f"  En büyük alt klasörler: {sub_str}")
        else:
            lines.append("• Standart XDG/kullanıcı dizinlerinde eşleşen uygulama klasörü bulunamadı.")
        if steam_games:
            real = [g for g in steam_games if not g["support_component"]]
            lines.append("• Steam'de kurulu oyunlar (Steam kaydındaki boyut): "
                         + (", ".join(f"{g['name']} {g['human']}" for g in real[:20]) or "yok"))
            if len(real) < len(steam_games):
                lines.append("• Steam destek bileşenleri (oyun değil): "
                             + ", ".join(f"{g['name']} {g['human']}" for g in steam_games if g["support_component"]))
        if pacman_pkgs:
            pkg_str = ", ".join(f"{p['package']} ({p['installed_size']})" for p in pacman_pkgs[:6])
            lines.append(f"• Pacman kurulu paket boyutu: {_fmt_bytes(pacman_total_bytes)} ({pkg_str})")
        lines.append(f"• Toplam ölçülen boyut: {_fmt_bytes(grand_total_bytes)} (kullanıcı/veri: {_fmt_bytes(total_user_bytes)}" + (f" + pacman: {_fmt_bytes(pacman_total_bytes)}" if pacman_total_bytes else "") + ")")
        if budget["truncated"]:
            lines.append("• Not: Dizin çok büyük olduğu için güvenlik süre/girdi sınırı doldu; yukarıdaki rakam alt sınırdır (kısmi tarama).")
        if budget["permission_skips"]:
            lines.append(f"• İzin nedeniyle atlanan öğe sayısı: {budget['permission_skips']}")

        return {
            "ok": True,
            "verified": True,
            "metadata_only": True,
            "query": clean_token,
            "locations": locations,
            "pacman_packages": pacman_pkgs,
            "steam_games": steam_games,
            "user_bytes": total_user_bytes,
            "pacman_bytes": pacman_total_bytes,
            "total_bytes": grand_total_bytes,
            "total_human": _fmt_bytes(grand_total_bytes),
            "truncated": budget["truncated"],
            "permission_skips": budget["permission_skips"],
            "summary": "\n".join(lines),
        }

    def diagnose_performance(self, *, focus: str = "general", cancel_event=None) -> dict[str, Any]:
        """Single-call parallel read-only comprehensive local system performance & resource diagnostic."""
        if focus != "general":
            return self._diagnose_focused_performance(focus=focus, cancel_event=cancel_event)

        from concurrent.futures import ThreadPoolExecutor
        import psutil
        from .guardian import read_failed_services, read_gpu_vram_usage, read_linux_psi, read_sensors_temps
        from .startup_briefing import read_boot_metrics

        def _safe(fn, default):
            try:
                return fn()
            except Exception:
                return default

        # Execute independent read-only collectors in parallel (~0.5-0.8s wall clock instead of 10+ sequential LLM turns)
        with ThreadPoolExecutor(max_workers=6, thread_name_prefix="jarvis-perf") as pool:
            f_psi = pool.submit(_safe, read_linux_psi, {})
            f_temps = pool.submit(_safe, read_sensors_temps, {})
            f_gpu = pool.submit(_safe, read_gpu_vram_usage, {})
            f_failed = pool.submit(_safe, read_failed_services, [])
            f_boot = pool.submit(_safe, lambda: read_boot_metrics(timeout_s=2.5), {})
            f_procs = pool.submit(_safe, lambda: self.inspect_processes(limit=10), {})
            f_hw = pool.submit(_safe, lambda: self.inspect_hardware_inventory(include_usb=False, include_audio=False, include_network=False), {})
            f_storage = pool.submit(_safe, lambda: self.inspect_storage_health(cancel_event=cancel_event), {})
            f_journal = pool.submit(_safe, lambda: self.query_journal(scope="both", priority="warning", lines=15, cancel_event=cancel_event), {})
            f_cores = pool.submit(_safe, lambda: self.inspect_coredumps(limit=5, cancel_event=cancel_event), {})

            vm = psutil.virtual_memory()
            sw = psutil.swap_memory()
            from ..telemetry import system_root
            dk = psutil.disk_usage(system_root())
            cpu_pct = round(float(psutil.cpu_percent(interval=0.10)), 1)
            load1, load5, load15 = (round(x, 2) for x in os.getloadavg())

            psi = f_psi.result()
            temps = f_temps.result()
            gpu = f_gpu.result()
            failed_raw = f_failed.result()
            boot = f_boot.result()
            proc_info = f_procs.result()
            hw_raw = f_hw.result()
            storage_raw = f_storage.result()
            journal_raw = f_journal.result()
            cores_raw = f_cores.result()

        if isinstance(failed_raw, dict):
            failed_units = list(failed_raw.get("system") or []) + list(failed_raw.get("user") or [])
        elif isinstance(failed_raw, list):
            failed_units = list(failed_raw)
        else:
            failed_units = []

        top_apps = list(proc_info.get("grouped_processes") or [])[:8]
        top_procs = list(proc_info.get("processes") or [])[:8]
        top_cpu = sorted(top_procs, key=lambda x: float(x.get("cpu") or 0.0), reverse=True)[:5]

        findings: list[str] = []
        if vm.percent >= 80.0:
            findings.append(f"RAM kullanımı yüksek (%{vm.percent:.1f}, boş {vm.available/(1024**3):.2f} GiB).")
        if sw.percent >= 35.0:
            findings.append(f"Swap kullanımı belirgin (%{sw.percent:.1f}).")
        if dk.percent >= 85.0:
            findings.append(f"Kök disk doluluğu yüksek (%{dk.percent:.1f}, boş {dk.free/(1024**3):.1f} GiB).")
        if failed_units:
            findings.append(f"Başarısız systemd servisleri var: {', '.join(failed_units[:5])}.")
        if isinstance(boot.get("total_s"), (int, float)) and boot["total_s"] >= 20.0:
            slow_top = (boot.get("slow_services") or [{}])[0]
            slow_note = f" (en uzun adım: {slow_top.get('unit')} {slow_top.get('seconds')} sn)" if slow_top.get("unit") else ""
            findings.append(f"Açılış süresi {boot['total_s']:.1f} sn{slow_note}.")

        collectors = {
            "hardware": hw_raw, "storage": storage_raw, "processes": proc_info,
            "journal": journal_raw, "coredumps": cores_raw,
        }
        unavailable = [name for name, result in collectors.items() if not result.get("ok")]
        if not isinstance(boot.get("total_s"), (int, float)):
            unavailable.append("boot")
        if cancel_event and cancel_event.is_set():
            return {"ok": False, "verified": False, "error": "Performans tanılaması iptal edildi."}

        summary = (
            f"CPU %{cpu_pct} (yük {load1}/{load5}/{load15}), RAM %{vm.percent:.1f} ({vm.available/(1024**3):.2f}/{vm.total/(1024**3):.2f} GiB boş), "
            f"Disk %{dk.percent:.1f} ({dk.free/(1024**3):.1f} GiB boş), Açılış {boot.get('total_s')} sn, "
            f"Başarısız servis: {len(failed_units)}. "
            + ("Erişilemeyen bölümler: " + ", ".join(unavailable) if unavailable else "Tanı özeti paralel toplandı.")
        )
        return {
            "ok": True,
            "verified": True,
            "complete_snapshot": not unavailable,
            "unavailable_sections": unavailable,
            "cpu_percent": cpu_pct,
            "cpu_count": psutil.cpu_count(logical=True),
            "loadavg": [load1, load5, load15],
            "ram": {
                "total_gib": round(vm.total / (1024 ** 3), 2),
                "used_pct": round(float(vm.percent), 1),
                "available_gib": round(vm.available / (1024 ** 3), 2),
            },
            "swap": {
                "used_gib": round(sw.used / (1024 ** 3), 2),
                "used_pct": round(float(sw.percent), 1),
            },
            "disk_root": {
                "used_pct": round(float(dk.percent), 1),
                "free_gib": round(dk.free / (1024 ** 3), 1),
            },
            "psi": psi,
            "temperatures": temps,
            "gpu": gpu,
            "boot": boot,
            "failed_services": failed_units,
            "top_memory_apps_pss": top_apps,
            "top_memory_processes": top_procs,
            "top_cpu_processes": top_cpu,
            "hardware_summary": str(hw_raw.get("summary") or "")[:1500],
            "storage_summary": str(storage_raw.get("summary") or "").partition("• Ayrıntılı SMART yolu:")[0][:1250],
            "journal_warnings_summary": str(journal_raw.get("summary") or "")[:900],
            "coredump_summary": str(cores_raw.get("summary") or "")[:700],
            "findings_tr": findings,
            "summary": summary,
        }

    def diagnose_portal_health(self, *, cancel_event=None) -> dict[str, Any]:
        """Read-only KDE/XDG portal health diagnostics (stale Qt/KF6 deleted libs & ABI mismatch detection).

        Never restarts shared desktop services automatically; returns clear Turkish diagnostics
        and safe recovery commands for user-authorized execution.
        """
        units = (
            "xdg-desktop-portal.service",
            "plasma-xdg-desktop-portal-kde.service",
            "xdg-document-portal.service",
        )
        services: list[dict[str, Any]] = []
        stale_services: list[dict[str, Any]] = []
        uid = os.getuid()

        for unit in units:
            st_res = run_safe_argv(
                ["/usr/bin/systemctl", "--user", "show", "-p", "ActiveState,SubState,MainPID", "--", unit],
                timeout_s=4.0,
                cancel_event=cancel_event,
            )
            props: dict[str, str] = {}
            for ln in (st_res.get("output") or "").splitlines():
                if "=" in ln:
                    k, v = ln.split("=", 1)
                    props[k.strip()] = v.strip()
            pid = int(props.get("MainPID") or 0) if str(props.get("MainPID") or "").isdigit() else 0
            deleted_libs: list[str] = []
            if pid > 1:
                try:
                    maps_path = Path(f"/proc/{pid}/maps")
                    if maps_path.is_file() and maps_path.stat().st_uid == uid:
                        seen_libs: set[str] = set()
                        for line in maps_path.read_text(encoding="utf-8", errors="ignore").splitlines():
                            if "(deleted)" in line and any(tok in line for tok in ("libQt6", "libKF6", "libPlasma", "libKirigami")):
                                lib_part = line.split()[-2] if len(line.split()) >= 2 else line.strip()
                                if lib_part not in seen_libs:
                                    seen_libs.add(lib_part)
                                    deleted_libs.append(lib_part)
                except OSError:
                    pass
            row = {
                "unit": unit,
                "active_state": props.get("ActiveState", "unknown"),
                "sub_state": props.get("SubState", "unknown"),
                "pid": pid,
                "deleted_qt_kf_libs": deleted_libs[:12],
                "stale_abi_risk": bool(deleted_libs),
            }
            services.append(row)
            if deleted_libs:
                stale_services.append(row)

        # Inspect recent journal for Qt private ABI / QML portal dialog failures
        jres = run_safe_argv(
            ["/usr/bin/journalctl", "--user", "-u", "plasma-xdg-desktop-portal-kde.service", "-n", "40", "--no-pager"],
            timeout_s=4.0,
            cancel_event=cancel_event,
        )
        abi_symptoms: list[str] = []
        for ln in (jres.get("output") or "").splitlines():
            if any(sig in ln for sig in ("Qt_6_PRIVATE_API", "QQmlApplicationEngine failed", "undefined symbol", "ScreenChooserDialog")):
                abi_symptoms.append(ln.strip()[:220])

        healthy = not stale_services and all(s["active_state"] == "active" for s in services[:2])
        recommendations: list[str] = []
        if stale_services:
            units_str = " ".join(s["unit"] for s in stale_services)
            recommendations.append(
                f"Qt/KDE kitaplık güncellemesi sonrası eski süreç bellekte silinmiş kütüphane tutuyor ({units_str}). "
                f"Aktif ekran paylaşımı veya dosya seçici açık değilken kullanıcı onayıyla "
                f"`systemctl --user restart {units_str}` çalıştırılması önerilir."
            )
        elif abi_symptoms:
            recommendations.append(
                "Günlükte eski Qt6 ABI/QML portal uyarısı görüldü ancak çalışan portal süreci güncel kitaplıklarla sağlıklı görünüyor."
            )

        lines = [
            f"KDE / XDG Portal sağlık tanısı: {'SAĞLIKLI' if healthy else 'ESKİ SÜREÇ / ABI UYUMSUZLUĞU TESPİT EDİLDİ'}",
        ]
        for s in services:
            flag = f" · UYARI: {len(s['deleted_qt_kf_libs'])} silinmiş Qt6/KF6 kitaplığı!" if s["stale_abi_risk"] else " · kitaplıklar güncel"
            lines.append(f"• {s['unit']}: {s['active_state']} ({s['sub_state']}, PID={s['pid']}){flag}")
        if recommendations:
            lines.append("• Güvenli kurtarma önerisi (otomatik yeniden başlatılmadı): " + " ".join(recommendations))

        return {
            "ok": True,
            "verified": True,
            "healthy": healthy,
            "services": services,
            "stale_services": stale_services,
            "abi_symptoms": abi_symptoms[-6:],
            "recommendations": recommendations,
            "auto_restarted": False,
            "summary": "\n".join(lines),
        }

    def inspect_disk_hogs(self, *, cancel_event=None) -> dict[str, Any]:
        """Read-only, privacy-safe disk space & cache usage investigation (metadata/sizes ONLY, ZERO deletions)."""
        home = Path.home()

        def _du_top(directory: Path, max_entries: int = 8) -> list[str]:
            if not directory.is_dir():
                return []
            # Run `du -s -B1` on direct non-hidden/visible child entries using basename-only labels so home path never leaks
            children: list[Path] = []
            try:
                for entry in directory.iterdir():
                    if entry.is_symlink():
                        continue
                    children.append(entry)
            except OSError:
                return []
            if not children:
                return []
            argv = ["/usr/bin/du", "-s", "-B1", "--"] + [str(c) for c in children[:60]]
            proc = subprocess.run(argv, capture_output=True, text=True, timeout=10, check=False, env={"PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8"})
            items: list[tuple[int, str]] = []
            for ln in (proc.stdout or "").splitlines():
                parts = ln.split("\t", 1)
                if len(parts) != 2:
                    continue
                try:
                    nbytes = int(parts[0].strip())
                except ValueError:
                    continue
                name = Path(parts[1].strip()).name
                if not name:
                    continue
                if nbytes >= 1024 ** 3:
                    human = f"{nbytes / (1024 ** 3):.2f} GiB"
                elif nbytes >= 1024 ** 2:
                    human = f"{nbytes / (1024 ** 2):.1f} MiB"
                else:
                    human = f"{nbytes / 1024:.0f} KiB"
                items.append((nbytes, f"{human}\t{name}"))
            items.sort(key=lambda x: x[0], reverse=True)
            return [x[1] for x in items[:max_entries]]

        df_res = run_safe_argv(["/usr/bin/df", "-h", "/", "/home", "/boot"], timeout_s=4.0, cancel_event=cancel_event)
        df_lines = [ln for ln in df_res["output"].splitlines() if ln.strip()][:8]

        pacman_cache = "okunamadı"
        pkg_dir = Path("/var/cache/pacman/pkg")
        if pkg_dir.is_dir():
            du_p = subprocess.run(["/usr/bin/du", "-s", "-B1", "--", str(pkg_dir)], capture_output=True, text=True, timeout=6, check=False)
            pkg_cnt = sum(1 for _ in pkg_dir.iterdir())
            sz_txt = "?"
            if du_p.stdout.strip():
                try:
                    pb = int(du_p.stdout.split()[0])
                    sz_txt = f"{pb / (1024 ** 3):.2f} GiB" if pb >= 1024 ** 3 else f"{pb / (1024 ** 2):.1f} MiB"
                except ValueError:
                    pass
            pacman_cache = f"{sz_txt} ({pkg_cnt} paket dosyası)"

        journal_usage = "okunamadı"
        j_res = run_safe_argv(["/usr/bin/journalctl", "--disk-usage", "--no-pager"], timeout_s=4.0, cancel_event=cancel_event)
        if j_res["exit_code"] == 0 and j_res["output"].strip():
            journal_usage = j_res["output"].strip().splitlines()[-1]

        trash_usage = "0 / yok"
        trash_dir = home / ".local" / "share" / "Trash"
        if trash_dir.is_dir():
            du_t = subprocess.run(["/usr/bin/du", "-s", "-B1", "--", str(trash_dir)], capture_output=True, text=True, timeout=4, check=False)
            if du_t.stdout.strip():
                try:
                    tb = int(du_t.stdout.split()[0])
                    trash_usage = f"{tb / (1024 ** 3):.2f} GiB" if tb >= 1024 ** 3 else f"{tb / (1024 ** 2):.1f} MiB"
                except ValueError:
                    pass

        cache_top = _du_top(home / ".cache", max_entries=8)
        local_share_top = _du_top(home / ".local" / "share", max_entries=6)

        lines = [
            "Salt okunur disk kullanımı ve temizlik adayları incelemesi (hiçbir dosya silinmedi ve kişisel içerik okunmadı):",
            "• Disk bölümleri (df -h):\n  " + "\n  ".join(df_lines),
            f"• Pacman paket önbelleği (/var/cache/pacman/pkg): {pacman_cache}",
            f"• Systemd günlük boyutu (journalctl --disk-usage): {journal_usage}",
            f"• Çöp kutusu (~/.local/share/Trash): {trash_usage}",
            "• En büyük ~/.cache alt klasörleri:\n  " + ("\n  ".join(cache_top) if cache_top else "okunamadı"),
            "• En büyük ~/.local/share alt klasörleri:\n  " + ("\n  ".join(local_share_top) if local_share_top else "okunamadı"),
        ]
        return {
            "ok": True,
            "verified": True,
            "df_lines": df_lines,
            "pacman_cache": pacman_cache,
            "journal_usage": journal_usage,
            "trash_usage": trash_usage,
            "cache_top": cache_top,
            "local_share_top": local_share_top,
            "summary": "\n".join(lines),
        }

    def check_updates(self, *, cancel_event=None, runtime_dir: Path | None = None) -> dict[str, Any]:
        """Read-only check of pending Arch/CachyOS updates, critical packages, and installed kernels (zero root/mutation)."""
        method = "none"
        pending_lines: list[str] = []
        note_tr = ""
        if Path("/usr/bin/checkupdates").is_file():
            method = "checkupdates"
            res = run_safe_argv(["/usr/bin/checkupdates"], timeout_s=22.0, max_bytes=131072, cancel_event=cancel_event)
            # checkupdates returns 0 when updates exist, 2 when up-to-date
            if res["exit_code"] in (0, 2):
                pending_lines = [ln.strip() for ln in res["output"].splitlines() if ln.strip() and "->" in ln]
            else:
                note_tr = f"checkupdates çıkış kodu {res['exit_code']}; yerel pacman -Qu yedeğine düşüldü."
                method = "pacman_Qu_fallback"
        if method in ("none", "pacman_Qu_fallback") and Path("/usr/bin/pacman").is_file():
            res = run_safe_argv(["/usr/bin/pacman", "-Qu"], timeout_s=8.0, max_bytes=131072, cancel_event=cancel_event)
            pending_lines = [ln.strip() for ln in res["output"].splitlines() if ln.strip() and "->" in ln]

        crit_re = re.compile(
            r"^(?:linux(?:-cachyos|-lts|-zen|-hardened)?|mesa|vulkan-radeon|lib32-vulkan-radeon|nvidia|"
            r"amd-ucode|intel-ucode|glibc|systemd|plasma-|kwin|qt6-base|wayland|pipewire|wireplumber|"
            r"limine|grub|mkinitcpio|pacman|archlinux-keyring|cachyos-keyring|btrfs-progs|snapper)\b",
            re.I,
        )
        critical_pending = [ln for ln in pending_lines if crit_re.search(ln)]

        running_kernel = ""
        uk = run_safe_argv(["/usr/bin/uname", "-r"], timeout_s=3.0, cancel_event=cancel_event)
        if uk["exit_code"] == 0:
            running_kernel = uk["output"].strip()

        installed_kernels: list[str] = []
        if Path("/usr/bin/pacman").is_file():
            pq = run_safe_argv(
                ["/usr/bin/pacman", "-Qs", "^linux($|-cachyos|-lts|-zen|-hardened)"],
                timeout_s=5.0,
                max_bytes=65536,
                cancel_event=cancel_event,
            )
            if pq["exit_code"] == 0:
                for ln in pq["output"].splitlines():
                    m = re.match(r"^local/(linux(?:-[a-z0-9]+)*)\s+(\S+)", ln.strip())
                    if m:
                        pkg_name, pkg_ver = m.group(1), m.group(2)
                        if not any(skip in pkg_name for skip in ("-headers", "-api-headers", "-firmware", "-tools", "-docs")):
                            installed_kernels.append(f"{pkg_name} {pkg_ver}")

        last_upgrade = ""
        plog = Path("/var/log/pacman.log")
        if plog.is_file():
            try:
                tail = plog.read_text(encoding="utf-8", errors="ignore").splitlines()[-400:]
                for ln in reversed(tail):
                    if "starting full system upgrade" in ln or "[ALPM] upgraded " in ln:
                        last_upgrade = ln[:120]
                        break
            except OSError:
                pass

        parsed_rows: list[dict[str, str]] = []
        all_parsed_rows: list[dict[str, str]] = []
        for idx, ln in enumerate(pending_lines):
            m_ln = re.match(r"^(\S+)\s+(\S+)\s*(?:->|→)\s*(\S+)", ln)
            if m_ln:
                row = {"name": m_ln.group(1), "old_version": m_ln.group(2), "new_version": m_ln.group(3)}
                all_parsed_rows.append(row)
                if idx < 40:
                    parsed_rows.append(row)
        enriched = build_structured_updates(parsed_rows, fetch_local_meta=bool(parsed_rows), cancel_event=cancel_event)

        sec_class: dict[str, Any] = {}
        try:
            from .guardian import classify_pending_security_updates
            rt_dir = runtime_dir
            if rt_dir is None:
                cand = Path.cwd() / ".runtime"
                if cand.is_dir():
                    rt_dir = cand
            sec_class = classify_pending_security_updates(rt_dir, all_parsed_rows)
        except Exception:
            sec_class = {}

        summary_lines = [
            f"Salt okunur güncelleme denetimi ({method}): {len(pending_lines)} bekleyen paket güncellemesi bulundu.",
            f"• Çalışan çekirdek: {running_kernel or 'bilinmiyor'} | Kurulu çekirdekler: {', '.join(installed_kernels) or 'bilinmiyor'}",
            f"• Son pacman güncelleme kaydı: {last_upgrade or 'okunamadı'}",
        ]
        if sec_class.get("summary_tr"):
            summary_lines.append(f"• Güvenlik ayrımı: {sec_class['summary_tr']}")
        if enriched["reboot_required"]:
            summary_lines.append("• Yeniden başlatma: Gerekli (" + "; ".join(enriched["reboot_reasons"][:4]) + ")")
        elif enriched["session_restart_recommended"]:
            summary_lines.append("• Yeniden başlatma: Tam yeniden başlatma gerekmez; oturum yenileme önerilir (" + "; ".join(enriched["session_restart_reasons"][:4]) + ")")
        elif pending_lines:
            summary_lines.append("• Yeniden başlatma: Bekleyen paketlerde çekirdek/temel sistem yeniden başlatma gereksinimi görünmüyor.")
        if note_tr:
            summary_lines.append(f"• Not: {note_tr}")
        if critical_pending:
            summary_lines.append(f"• Dikkat gerektiren kritik paketler ({len(critical_pending)}): " + "; ".join(critical_pending[:12]))
        if pending_lines:
            summary_lines.append("• İlk bekleyen paketler: " + "; ".join(pending_lines[:15]))
        else:
            summary_lines.append("• Bekleyen paket görünmüyor (sistem güncel).")

        return {
            "ok": True,
            "verified": True,
            "method": method,
            "pending_count": len(pending_lines),
            "pending_sample": pending_lines[:40],
            "critical_pending_count": len(critical_pending),
            "critical_pending": critical_pending[:25],
            "structured_updates": enriched["structured_updates"],
            "reboot_required": enriched["reboot_required"],
            "reboot_reasons": enriched["reboot_reasons"],
            "session_restart_recommended": enriched["session_restart_recommended"],
            "session_restart_reasons": enriched["session_restart_reasons"],
            "running_kernel": running_kernel,
            "installed_kernels": installed_kernels,
            "last_upgrade_log": last_upgrade,
            "security_classification": sec_class,
            "confirmed_security_fixes": list(sec_class.get("confirmed_security_fixes") or []),
            "security_sensitive_unverified": list(sec_class.get("security_sensitive_unverified") or []),
            "summary": "\n".join(summary_lines),
        }

    def register_capabilities(self, registry: CapabilityRegistry, *, file_service=None) -> None:
        specs = [
            CapabilitySpec(
                name="system.display_modes",
                title_tr="KDE ekranlarının etkin kiplerini, ölçekleme ve DPI durumunu oku",
                description_tr="KScreen üzerinden bağlı ekranın bağlantı adını, etkin çözünürlük, Hz, Wayland ölçek (scale), etkin/fiziksel DPI, KDE zorunlu yazı tipi DPI ve desteklenen kipleri okur. Ayar değiştirmez.",
                category="system",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={"type": "object", "additionalProperties": False},
                handler=lambda p, ctx, h: self.inspect_display_modes(),
                source="system",
            ),
            CapabilitySpec(
                name="system.hardware_inventory",
                title_tr="Sistem donanım, anakart, BIOS/UEFI, GPU, RAM, depolama, ağ, ses ve USB envanterini oku",
                description_tr="Ayrıcalıksız /sys/class/dmi/id, /proc/cpuinfo, lscpu, lspci, lsblk, lsusb, wpctl ve psutil ile CPU, anakart (model+revizyon), BIOS/UEFI (üretici+sürüm+tarih), GPU, RAM, depolama, ağ, ses, USB ve dağıtım/Wayland bilgilerini seri numarası okumadan döner.",
                category="system",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={
                    "type": "object",
                    "properties": {
                        "include_usb": {"type": "boolean"},
                        "include_audio": {"type": "boolean"},
                        "include_network": {"type": "boolean"},
                        "include_services": {"type": "boolean"},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.inspect_hardware_inventory(
                    include_usb=bool(p.get("include_usb", True)),
                    include_audio=bool(p.get("include_audio", True)),
                    include_network=bool(p.get("include_network", True)),
                    include_services=bool(p.get("include_services", False)),
                ),
                source="system",
            ),
            CapabilitySpec(
                name="system.network_inspect",
                title_tr="Ağ ve internet durumunu denetle",
                description_tr="Aktif arayüzleri, varsayılan geçidi ve DNS ayarlarını okur.",
                category="system",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                max_retries=1,
                input_schema={
                    "type": "object",
                    "properties": {"probe_connectivity": {"type": "boolean"}},
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.inspect_network(
                    probe_connectivity=bool(p.get("probe_connectivity", False)),
                    cancel_event=h.cancel_event,
                ),
                source="system",
            ),
            CapabilitySpec(
                name="system.services_inspect",
                title_tr="Çalışan ve etkin sistem/kullanıcı servislerini bağımlılık ve kaynak kullanımıyla incele",
                description_tr="Systemd sistem ve kullanıcı servislerini, zamanlayıcıları, bellek/CPU kullanımını, ters bağımlılıkları ve çekirdek/isteğe bağlı ayrımını salt okunur inceler.",
                category="system",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={
                    "type": "object",
                    "properties": {
                        "scope": {"type": "string", "enum": ["system", "user", "both"]},
                        "state": {"type": "string", "enum": ["running", "active", "enabled", "all"]},
                        "include_timers": {"type": "boolean"},
                        "limit": {"type": "integer", "minimum": 5, "maximum": 80},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.inspect_services(
                    scope=str(p.get("scope", "both")),
                    state=str(p.get("state", "running")),
                    include_timers=bool(p.get("include_timers", True)),
                    limit=int(p.get("limit", 40)),
                    cancel_event=h.cancel_event,
                ),
                source="system",
            ),
            CapabilitySpec(
                name="system.services_failed",
                title_tr="Başarısız systemd servislerini denetle",
                description_tr="Sistem ve kullanıcı kapsamında failed durumundaki servisleri listeler.",
                category="system",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                max_retries=1,
                input_schema={
                    "type": "object",
                    "properties": {"include_user": {"type": "boolean"}},
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.inspect_failed_services(
                    include_user=bool(p.get("include_user", True)),
                    cancel_event=h.cancel_event,
                ),
                source="system",
            ),
            CapabilitySpec(
                name="system.service_status",
                title_tr="Belirli bir systemd servisini incele",
                description_tr="Bir systemd servisinin aktiflik, açılış durumu ve PID bilgisini okur.",
                category="system",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={
                    "type": "object",
                    "required": ["unit"],
                    "properties": {
                        "unit": {"type": "string", "minLength": 1, "maxLength": 80},
                        "scope": {"type": "string", "enum": ["system", "user"]},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.inspect_service_status(
                    p["unit"], scope=p.get("scope", "system"), cancel_event=h.cancel_event
                ),
                source="system",
            ),
            CapabilitySpec(
                name="system.processes_inspect",
                title_tr="Kullanıcı süreçlerini incele",
                description_tr="Tekil süreçleri ve taranan tüm süreçlerden hesaplanan uygulama gruplarını döndürür. RAM sıralaması veya tablo için group_only=true kullan; limit bu durumda grup sayısıdır.",
                category="system",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={
                    "type": "object",
                    "properties": {
                        "name_filter": {"type": "string", "maxLength": 80},
                        "group_only": {"type": "boolean"},
                        "limit": {"type": "integer", "minimum": 1, "maximum": 30},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.inspect_processes(
                    name_filter=p.get("name_filter", ""), limit=int(p.get("limit", 12)), group_only=p.get("group_only", False)
                ),
                source="system",
            ),
            CapabilitySpec(
                name="system.disks_inspect",
                title_tr="Disk ve dosya sistemi durumunu incele",
                description_tr="Btrfs alt birimlerini tekilleştirerek yerel disk kapasitelerini okur.",
                category="system",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={"type": "object", "properties": {}, "additionalProperties": False},
                handler=lambda p, ctx, h: self.inspect_disks(),
                source="system",
            ),
            CapabilitySpec(
                name="system.diagnostics",
                title_tr="CachyOS/Arch sistem tanılaması yap",
                description_tr="Anlık donanım, sıcaklık, servis ve hata günlüklerini dağıtıma uygun inceler.",
                category="system",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={"type": "object", "properties": {}, "additionalProperties": False},
                handler=lambda p, ctx, h: self.inspect_diagnostics(),
                source="system",
            ),
            CapabilitySpec(
                name="system.safe_command",
                title_tr="İzinli salt okunur sistem komutu çalıştır",
                description_tr="Yalnızca önceden tanımlı salt okunur /usr/bin komutlarını shell olmadan çalıştırır.",
                category="system",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={
                    "type": "object",
                    "required": ["preset"],
                    "properties": {"preset": {"type": "string", "enum": sorted(ALLOWLISTED_READONLY_COMMANDS)}},
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.run_allowlisted_command(p["preset"], cancel_event=h.cancel_event),
                source="system",
            ),
            CapabilitySpec(
                name="system.service_logs",
                title_tr="Servis günlüklerini incele",
                description_tr="Belirli bir systemd servisinin bu açılıştaki son günlük satırlarını okur.",
                category="system",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={
                    "type": "object",
                    "required": ["unit"],
                    "properties": {
                        "unit": {"type": "string", "minLength": 1, "maxLength": 80},
                        "scope": {"type": "string", "enum": ["system", "user"]},
                        "lines": {"type": "integer", "minimum": 1, "maximum": 50},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.inspect_service_logs(
                    p["unit"], scope=p.get("scope", "system"), lines=int(p.get("lines", 20)), cancel_event=h.cancel_event
                ),
                source="system",
            ),
            CapabilitySpec(
                name="system.service_dependencies",
                title_tr="Servis bağımlılık ve etkisini incele",
                description_tr="Bir systemd servisinin bağımlı olduğu ve kendisinden etkilenen birimleri raporlar.",
                category="system",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={
                    "type": "object",
                    "required": ["unit"],
                    "properties": {
                        "unit": {"type": "string", "minLength": 1, "maxLength": 80},
                        "scope": {"type": "string", "enum": ["system", "user"]},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.inspect_service_dependencies(
                    p["unit"], scope=p.get("scope", "system"), cancel_event=h.cancel_event
                ),
                source="system",
            ),
            CapabilitySpec(
                name="system.service_lifecycle",
                title_tr="Servis başlat/durdur/yeniden başlat (güvenli plan/kullanıcı)",
                description_tr="Kullanıcı servislerini onaylı yönetir; sistem servisleri için güvenli etki önizlemesi üretir.",
                category="system",
                risk=RiskLevel.MEDIUM,
                read_only=False,
                reversible=True,
                idempotent=False,
                requires_approval_in_root=True,
                input_schema={
                    "type": "object",
                    "required": ["unit", "action"],
                    "properties": {
                        "unit": {"type": "string", "minLength": 1, "maxLength": 80},
                        "action": {"type": "string", "enum": ["start", "stop", "restart"]},
                        "scope": {"type": "string", "enum": ["system", "user"]},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.plan_service_lifecycle(
                    p["unit"], p["action"], scope=p.get("scope", "system"), cancel_event=h.cancel_event
                ),
                source="system",
            ),
            CapabilitySpec(
                name="system.backup_status",
                title_tr="Snapshot ve yedekleme durumunu incele",
                description_tr="Snapper, Btrfs, Limine ve harici yedek araçlarını (Restic/Borg) ayrı kapsamlarla raporlar.",
                category="system",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={"type": "object", "properties": {}, "additionalProperties": False},
                handler=lambda p, ctx, h: self.inspect_snapshots_and_backups(cancel_event=h.cancel_event),
                source="system",
            ),
            CapabilitySpec(
                name="system.diagnose_app_launch",
                title_tr="Açılmayan uygulamanın kök nedenini araştır",
                description_tr="Uygulama ikilisini, izinlerini, eksik paylaşımlı kitaplıklarını (ldd), coredump ve kullanıcı günlüklerini inceler.",
                category="system",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={
                    "type": "object",
                    "required": ["app"],
                    "properties": {"app": {"type": "string", "minLength": 1, "maxLength": 80}},
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.diagnose_app_launch(str(p["app"]), cancel_event=h.cancel_event),
                source="system",
            ),
            CapabilitySpec(
                name="system.diagnose_update_errors",
                title_tr="Sistem güncellemesi ve pacman hatalarını tanıla",
                description_tr="Pacman kilit dosyası, pacman.log hata satırları, /, /boot disk alanı ve Limine eşitleme durumunu salt okunur inceler.",
                category="system",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={"type": "object", "properties": {}, "additionalProperties": False},
                handler=lambda p, ctx, h: self.diagnose_update_errors(cancel_event=h.cancel_event),
                source="system",
            ),
            CapabilitySpec(
                name="system.journal_query",
                title_tr="Yapısal sistem/kullanıcı günlüğü (journalctl) sorgula",
                description_tr="Birim, kapsam, öncelik ve metin filtresiyle mevcut açılıştaki günlük kayıtlarını güvenli okur.",
                category="system",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={
                    "type": "object",
                    "properties": {
                        "unit": {"type": "string", "maxLength": 80},
                        "scope": {"type": "string", "enum": ["system", "user", "both"]},
                        "priority": {"type": "string", "enum": ["", "emerg", "alert", "crit", "err", "warning", "notice", "info"]},
                        "contains": {"type": "string", "maxLength": 80},
                        "since": {
                            "type": "string",
                            "maxLength": 32,
                        },
                        "include_coredumps": {"type": "boolean"},
                        "kernel_only": {"type": "boolean"},
                        "lines": {"type": "integer", "minimum": 1, "maximum": 60},
                        "offset": {"type": "integer", "minimum": 0, "maximum": 500},
                        "deduplicate": {"type": "boolean"},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.query_journal(
                    unit=str(p.get("unit", "")),
                    scope=str(p.get("scope", "system")),
                    priority=str(p.get("priority", "warning")),
                    contains=str(p.get("contains", "")),
                    since=str(p.get("since", "")),
                    include_coredumps=bool(p.get("include_coredumps", False)),
                    kernel_only=bool(p.get("kernel_only", False)),
                    lines=int(p.get("lines", 30)),
                    offset=int(p.get("offset", 0)),
                    deduplicate=bool(p.get("deduplicate", True)),
                    cancel_event=h.cancel_event,
                ),
                source="system",
            ),
            CapabilitySpec(
                name="system.read_unit_config",
                title_tr="Systemd servis birim tanımını oku",
                description_tr="Bir systemd servisinin yapılandırma dosyasını (`systemctl cat`) salt okunur inceler.",
                category="system",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={
                    "type": "object",
                    "required": ["unit"],
                    "properties": {
                        "unit": {"type": "string", "minLength": 1, "maxLength": 80},
                        "scope": {"type": "string", "enum": ["system", "user"]},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.read_unit_config(
                    str(p["unit"]), scope=str(p.get("scope", "system")), cancel_event=h.cancel_event
                ),
                source="system",
            ),
            CapabilitySpec(
                name="system.package_check",
                title_tr="Paket kurulumu ve dosya bütünlüğünü denetle",
                description_tr="Belirli bir paketin kurulu olup olmadığını ve eksik/bozuk dosyası bulunup bulunmadığını (`pacman -Qk`) kontrol eder.",
                category="system",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={
                    "type": "object",
                    "required": ["package"],
                    "properties": {"package": {"type": "string", "minLength": 1, "maxLength": 80}},
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.check_package_integrity(str(p["package"]), cancel_event=h.cancel_event),
                source="system",
            ),
            CapabilitySpec(
                name="system.inspect_executable",
                title_tr="Sistem yürütülebilir dosyasını salt okunur incele",
                description_tr="/usr/bin veya PATH içindeki bir programın varlığını, +x iznini, eksik ldd kitaplıklarını ve pacman paket sahibini güvenli kontrol eder.",
                category="system",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={
                    "type": "object",
                    "required": ["target"],
                    "properties": {"target": {"type": "string", "minLength": 1, "maxLength": 160}},
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.inspect_executable(str(p["target"]), cancel_event=h.cancel_event),
                source="system",
            ),
            CapabilitySpec(
                name="system.diagnose_network_dns",
                title_tr="Ağ, NetworkManager ve DNS çözümlemesini tanıla",
                description_tr="Ağ yavaşlığı veya kopmasında önce kullan: NetworkManager bağlantısı, rota, ağ geçidi, DNS ve HTTPS erişimini ölçer; gecikme/kayıp/hız için system_network_quality.",
                category="system",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={
                    "type": "object",
                    "properties": {"host": {"type": "string", "maxLength": 120}},
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.diagnose_network_dns(
                    host=str(p.get("host", "")), probe_external=bool(ctx.get("allow_web_tools", True)), cancel_event=h.cancel_event
                ),
                source="system",
            ),
            CapabilitySpec(
                name="system.network_quality",
                title_tr="Ağ kalitesini ölç: gecikme, oynama, paket kaybı, DNS süresi, indirme hızı",
                description_tr=("İnternet yavaşlığı veya kopmasında kullan: ağ geçidine ve internete 10'ar paketle gecikme/"
                                "oynama/paket kaybı, DNS süresi, bağlantı hızı ve arayüz hata sayaçlarını ölçer; "
                                "download=true ile tek akışlı gerçek indirme örneği (~25 MB, en çok 10 sn) alır."),
                category="system",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                timeout_s=40.0,
                input_schema={
                    "type": "object",
                    "properties": {"download": {"type": "boolean"}},
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.measure_network_quality(
                    download=bool(p.get("download", True)) and bool(ctx.get("allow_web_tools", True)),
                    cancel_event=h.cancel_event),
                source="system",
            ),
            CapabilitySpec(
                name="system.process_network_usage",
                title_tr="Süreç başına ağ kullanımını ekransız ölç",
                description_tr=("Hangi programın ne kadar indirip yüklediğini ekran veya Sistem Monitörü açmadan ölçer: "
                                "kullanıcının süreçlerindeki TCP bağlantı sayaçlarını iki kez okuyup gerçek hızı verir; "
                                "UDP/QUIC sayaçsız olduğu için yalnız açık UDP soketlerini bildirir."),
                category="system",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                timeout_s=30.0,
                input_schema={
                    "type": "object",
                    "properties": {
                        "seconds": {"type": "number", "minimum": 1, "maximum": 15},
                        "limit": {"type": "integer", "minimum": 1, "maximum": 20},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.measure_process_network(
                    seconds=float(p.get("seconds", 5)), limit=int(p.get("limit", 10)), cancel_event=h.cancel_event),
                source="system",
            ),
            CapabilitySpec(
                name="system.validate_config_file",
                title_tr="Yapılandırma dosyasının sözdizimini ve zorunlu anahtarlarını doğrula",
                description_tr="Çalışma alanındaki JSON, TOML, INI veya KEY=VALUE dosyasının sözdizimini ve zorunlu anahtarlarını bağımsız doğrular.",
                category="system",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={
                    "type": "object",
                    "required": ["path"],
                    "properties": {
                        "path": {"type": "string", "minLength": 1, "maxLength": 300},
                        "required_keys": {"type": "array", "items": {"type": "string", "maxLength": 80}, "maxItems": 20},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.validate_config_file(
                    str(p["path"]),
                    required_keys=list(p.get("required_keys") or []),
                    file_service=file_service,
                ),
                source="system",
            ),
            CapabilitySpec(
                name="system.verify_python_script",
                title_tr="Python betiğini ağsız yalıtımda çalıştır",
                description_tr="SHA-256 ile sabitlenen Python betiğini Root modunda ağsız çalıştırır. imports önce sınanır. support_files seçilen Python kaynaklarını salt okunur /app dizininde ve modül yolunda sunar. test_runs=2 iki ayrı süreçte aynı geçici veriyi kullanır. virtual_display=true özel X11 oturumunda GUI sınaması yapar. Betiğe işlevsel doğrulamalar ekle ve çıktıyı denetle.",
                timeout_s=30.0,
                category="system", risk=RiskLevel.LOW, read_only=False, requires_approval_in_root=False,
                input_schema={"type": "object", "required": ["path", "expected_sha256"], "properties": {
                    "path": {"type": "string", "maxLength": 300},
                    "expected_sha256": {"type": "string", "pattern": "[0-9a-f]{64}"},
                    "imports": {"type": "array", "maxItems": 12, "items": {"type": "string", "maxLength": 100}},
                    "test_runs": {"type": "integer", "minimum": 1, "maximum": 2},
                    "virtual_display": {"type": "boolean"},
                    "support_files": {"type": "array", "maxItems": 4, "items": {
                        "type": "object", "required": ["path", "expected_sha256"],
                        "properties": {"path": {"type": "string", "maxLength": 300},
                                       "expected_sha256": {"type": "string", "pattern": "[0-9a-f]{64}"}},
                        "additionalProperties": False,
                    }},
                }, "additionalProperties": False},
                handler=lambda p, ctx, h: self.verify_python_script(
                    p["path"], p["expected_sha256"], file_service=file_service,
                    root_override=Path(ctx["workspace_root"]) if ctx.get("workspace_root") else None,
                    imports=p.get("imports", ()), test_runs=p.get("test_runs", 1),
                    virtual_display=p.get("virtual_display", False),
                    support_files=p.get("support_files", ()),
                    cancel_event=h.cancel_event,
                ),
                source="system",
            ),
            CapabilitySpec(
                name="system.verify_gui_app",
                title_tr="Üretilen GUI uygulamasını Wayland üzerinde gerçekçi doğrula",
                description_tr="SHA-256 ile sabitlenen Python GUI uygulamasını yalıtılmış KDE Wayland oturumunda normal kullanıcıyla açar; duyarlı boyutlandırma (640x480/1024x700/1440x900), büyütme, tam ekran, geri yükleme, etkileşim, boş/siyah ekran kusur tespiti, temiz kapanış, veri kalıcılığı ve ayrı süreçte yeniden açmayı (Process #1 → #2) sahip verisine dokunmadan doğrular.",
                timeout_s=35.0,
                category="system",
                risk=RiskLevel.LOW,
                read_only=False,
                requires_approval_in_root=False,
                input_schema={
                    "type": "object",
                    "required": ["path", "expected_sha256"],
                    "properties": {
                        "path": {"type": "string", "maxLength": 300},
                        "expected_sha256": {"type": "string", "pattern": "[0-9a-f]{64}"},
                        "support_files": {
                            "type": "array",
                            "maxItems": 4,
                            "items": {
                                "type": "object",
                                "required": ["path", "expected_sha256"],
                                "properties": {
                                    "path": {"type": "string", "maxLength": 300},
                                    "expected_sha256": {"type": "string", "pattern": "[0-9a-f]{64}"},
                                },
                                "additionalProperties": False,
                            },
                        },
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self._verify_gui_app(
                    p["path"],
                    p["expected_sha256"],
                    file_service=file_service,
                    root_override=Path(ctx["workspace_root"]) if ctx.get("workspace_root") else None,
                    support_files=p.get("support_files", ()),
                    cancel_event=h.cancel_event,
                ),
                source="system",
            ),
            CapabilitySpec(
                name="system.check_script_syntax",
                title_tr="Betik veya systemd dosyasının statik sözdizimini doğrula",
                description_tr="Çalışma alanındaki .py (py_compile), .sh (bash -n) veya .service (systemd-analyze verify) dosyalarını çalıştırmadan statik doğrular.",
                category="system",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={
                    "type": "object",
                    "required": ["path"],
                    "properties": {"path": {"type": "string", "minLength": 1, "maxLength": 300}},
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.check_script_syntax(
                    str(p["path"]), file_service=file_service,
                    root_override=Path(ctx["workspace_root"]) if ctx.get("workspace_root") else None,
                    cancel_event=h.cancel_event
                ),
                source="system",
            ),
            CapabilitySpec(
                name="system.inspect_usb_state",
                title_tr="Canlı USB güç, çalışma durumu ve 7 günlük USB/HID günlüklerini incele",
                description_tr="Salt okunur olarak /sys/bus/usb/devices/*/power/{control,autosuspend_delay_ms,runtime_status} değerlerini ve 7 günlük çekirdek USB/HID hata günlüklerini inceler; değişiklik önermeden önce mevcut canlı durumu doğrular.",
                category="system",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={
                    "type": "object",
                    "properties": {
                        "device_filter": {"type": "string", "maxLength": 64},
                        "include_journal": {"type": "boolean"},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.inspect_usb_state(
                    device_filter=str(p.get("device_filter", "")),
                    include_journal=bool(p.get("include_journal", True)),
                    cancel_event=h.cancel_event,
                ),
                source="system",
            ),
            CapabilitySpec(
                name="system.diagnose_hardware_audio_gpu",
                title_tr="GPU sürücüsü, PipeWire/ALSA/USB ses sürücüleri, dinleyen portlar ve blok diskleri tanıla",
                description_tr="lspci -k, /proc/asound/cards + sysfs, lsusb -t, wpctl status, ss -tulpn ve lsblk ile salt okunur donanım/sürücü/ses/port/disk tanılaması yapar.",
                category="system",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={"type": "object", "properties": {}, "additionalProperties": False},
                handler=lambda p, ctx, h: self.diagnose_hardware_audio_gpu(cancel_event=h.cancel_event),
                source="system",
            ),
            CapabilitySpec(
                name="system.storage_health",
                title_tr="SSD/HDD depolama sağlığı ve SMART telemetrisini denetle",
                description_tr="Ayrıcalıksız UDisks2 D-Bus ve sysfs üzerinden NVMe/ATA disk modeli, firmware, sıcaklık, çalışma saati, kritik uyarı ve self-test SMART verilerini seri numarası sızdırmadan raporlar; yalnızca root gerektiren SMART sayaçlarını açıkça ayırır.",
                category="system",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={"type": "object", "properties": {}, "additionalProperties": False},
                handler=lambda p, ctx, h: self.inspect_storage_health(cancel_event=h.cancel_event),
                source="system",
            ),
            CapabilitySpec(
                name="system.app_storage_usage",
                title_tr="Uygulama ve kullanıcı dizini disk boyutunu metadata-only ölç",
                description_tr="Uygulamaların, kullanıcı dizinlerinin ve Steam'de kurulu oyunların (tek tek) disk boyutunu ölçer; dosya içeriği okumaz, hassas dizinlere girmez.",
                category="system",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                timeout_s=15.0,
                input_schema={
                    "type": "object",
                    "properties": {
                        "app": {"type": "string", "maxLength": 80},
                        "include_subdirectories": {"type": "boolean"},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.inspect_app_storage_usage(
                    app=str(p.get("app", "")),
                    include_subdirectories=bool(p.get("include_subdirectories", True)),
                    cancel_event=h.cancel_event,
                ),
                source="system",
            ),
            CapabilitySpec(
                name="system.check_updates",
                title_tr="Bekleyen paket güncellemelerini ve kurulu kernelleri salt okunur denetle",
                description_tr="checkupdates / pacman -Qu ile bekleyen güncelleme sayısını, kritik paket risklerini (kernel/mesa/kwin/systemd) ve kurulu kernelleri değişiklik yapmadan raporlar.",
                category="system",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                timeout_s=28.0,
                input_schema={"type": "object", "properties": {}, "additionalProperties": False},
                handler=lambda p, ctx, h: self.check_updates(
                    cancel_event=h.cancel_event,
                    runtime_dir=getattr(ctx, "runtime_dir", None),
                ),
                source="system",
            ),
            CapabilitySpec(
                name="system.inspect_disk_hogs",
                title_tr="Disk alanını en çok tüketen önbellek ve dizinleri salt okunur incele",
                description_tr="df -h, pacman önbelleği, journalctl boyutu, Çöp Kutusu ve ~/.cache boyutlarını dosya silmeden ve içerik okumadan raporlar.",
                category="system",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={"type": "object", "properties": {}, "additionalProperties": False},
                handler=lambda p, ctx, h: self.inspect_disk_hogs(cancel_event=h.cancel_event),
                source="system",
            ),
            CapabilitySpec(
                name="system.coredump_inspect",
                title_tr="Coredump çökme kayıtlarını komut satırı ve yığın iziyle incele",
                description_tr="Ayrıcalıksız coredumpctl list/info ile çökmenin hangi uygulama/betikten (Command Line, User Unit, Signal, üst yığın izi) kaynaklandığını doğrular.",
                category="system",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                timeout_s=20.0,
                input_schema={
                    "type": "object",
                    "properties": {
                        "since": {"type": "string", "maxLength": 32},
                        "pid": {"type": "integer", "minimum": 1},
                        "executable": {"type": "string", "maxLength": 80},
                        "limit": {"type": "integer", "minimum": 1, "maximum": 10},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.inspect_coredumps(
                    since=str(p.get("since", "7 days ago")),
                    pid=p.get("pid"),
                    executable=str(p.get("executable", "")),
                    limit=int(p.get("limit", 8)),
                    cancel_event=h.cancel_event,
                ),
                source="system",
            ),
            CapabilitySpec(
                name="system.privileged_hardware_info",
                title_tr="Polkit yetkili salt okunur donanım/snapshot incelemesi",
                description_tr="Root modunda doğrudan KDE Polkit yetkilendirmesiyle sabit salt okunur okuma yapar (ram_dmi: dmidecode Type 16/17; snapper_snapshots: snapper root list; smart_nvme: smartctl -H -A). Seri numaraları gizlenir, sistemde değişiklik yapılmaz.",
                category="system",
                risk=RiskLevel.MEDIUM,
                read_only=False,
                reversible=True,
                idempotent=True,
                requires_approval_in_root=True,
                timeout_s=65.0,
                input_schema={
                    "type": "object",
                    "required": ["target"],
                    "properties": {
                        "target": {"type": "string", "enum": ["ram_dmi", "snapper_snapshots", "smart_nvme"]},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.inspect_privileged_hardware_info(
                    str(p["target"]), cancel_event=h.cancel_event
                ),
                source="system",
            ),
            CapabilitySpec(
                name="system.diagnose_performance",
                title_tr="Sistem performansını, PSS bellek kullanımını, PSI baskısını ve açılış gecikmelerini tanıla",
                description_tr="Tek çağrıda donanım/depolama sağlığı, PSS, yük, PSI, sıcaklık, açılış, servis, günlük ve çökme özetleri. focus isteğe bağlı.",
                category="system",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={
                    "type": "object",
                    "properties": {"focus": {"type": "string", "enum": ["general", "gaming_fps", "memory", "cpu"]}},
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.diagnose_performance(focus=p.get("focus", "general"), cancel_event=h.cancel_event),
                source="system",
            ),
            CapabilitySpec(
                name="system.diagnose_portal_health",
                title_tr="KDE/XDG portal süreç sağlığını ve Qt6 ABI uyumunu denetle",
                description_tr="Çalışan KDE portal süreçlerindeki silinmiş Qt6/KF6 kitaplıklarını ve ABI uyumsuzluk belirtilerini salt okunur tanılar; servisleri otomatik yeniden başlatmaz.",
                category="system",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={"type": "object", "properties": {}, "additionalProperties": False},
                handler=lambda p, ctx, h: self.diagnose_portal_health(cancel_event=h.cancel_event),
                source="system",
            ),
        ]
        for spec in specs:
            registry.register(spec, replace=True)
