"""Lightweight real-time Linux security monitor for Yaver Guardian.

Architecture (zero root required for Layer A, zero AI quota, <5 MiB RAM):
- Direct Linux kernel `inotify` via `libc` ctypes (no external daemon or subprocess):
  watches metadata/access events on password stores, browser cookie/login databases,
  persistence locations, and readable sensitive system/shell files WITHOUT EVER
  opening or reading secret, cookie, token, or password contents.
- Real-time accessor attribution via `/proc/<pid>/fd` symlink matching & `/proc/<pid>/exe`:
  separates legitimate owning applications (e.g. Brave -> Brave profile, KWallet -> kwalletd,
  gpg -> .gnupg, ssh -> .ssh) from suspicious non-owning processes.
- Lightweight incremental process, outbound network, and journald privilege-escalation watcher
  with per-target cooldown deduplication so minor or repeated events never spam notifications.
"""
from __future__ import annotations
from ..paths import project_root as _yaver_root

import stat
import ctypes
import ctypes.util
import json
import os
from pathlib import Path
import queue
import re
import select
import shutil
import struct
import subprocess
import threading
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Callable

# Linux inotify constants (x86_64 / aarch64)
IN_ACCESS = 0x00000001
IN_MODIFY = 0x00000002
IN_ATTRIB = 0x00000004
IN_CLOSE_WRITE = 0x00000008
IN_MOVED_TO = 0x00000080
IN_CREATE = 0x00000100
IN_OPEN = 0x00000020
IN_ISDIR = 0x40000000
IN_DONT_FOLLOW = 0x02000000
IN_NONBLOCK = 0x00000800
IN_CLOEXEC = 0x00080000

_INOTIFY_EVENT_HDR = struct.Struct("iIII")

# Browser sensitive filenames monitored for metadata/open events (contents NEVER read)
_BROWSER_SENSITIVE_NAMES = frozenset({
    "cookies", "cookies-journal", "login data", "login data-journal",
    "login data for account", "web data", "cookies.sqlite", "cookies.sqlite-wal",
    "logins.json", "key4.db", "cert9.db", "signons.sqlite",
})

# Legitimate process basenames allowed to access their own protected stores
_LEGIT_PASSWORD_APPS: dict[str, frozenset[str]] = {
    "kwalletd": frozenset({"kwalletd6", "kwalletd5", "ksecretd", "kded6", "kded5", "kwalletmanager5", "kwalletmanager"}),
    "keyrings": frozenset({"gnome-keyring-daemon", "gnome-keyring-d", "seahorse", "keepassxc", "ksecretd"}),
    "gnupg": frozenset({"gpg", "gpg2", "gpg-agent", "keyboxd", "dirmngr", "scdaemon", "gpgsm", "pinentry", "pinentry-qt", "pinentry-gtk"}),
    "ssh": frozenset({"ssh", "ssh-agent", "ssh-add", "ssh-keygen", "scp", "sftp", "git", "git-remote-https", "rsync"}),
}

_LEGIT_BROWSER_APPS: dict[str, frozenset[str]] = {
    "brave": frozenset({"brave", "brave-browser", "chrome_crashpad_handler"}),
    "chrome": frozenset({"chrome", "google-chrome", "google-chrome-stable", "chrome_crashpad_handler"}),
    "chromium": frozenset({"chromium", "chromium-browser", "chrome_crashpad_handler"}),
    "firefox": frozenset({"firefox", "firefox-bin", "firefox-esr", "librewolf", "zen-bin", "waterfox"}),
}

_SENSITIVE_SYSTEM_EDITORS = frozenset({"pacman", "pamac-daemon", "systemd", "useradd", "usermod", "passwd", "visudo", "groupadd"})

_TRUSTED_SYSTEM_BIN_PREFIXES = (
    "/usr/bin/", "/usr/sbin/", "/usr/lib/", "/usr/libexec/", "/bin/", "/sbin/",
    "/opt/brave-bin/", "/opt/google/", "/opt/chromium/", "/opt/firefox/",
    "/opt/vivaldi/", "/opt/microsoft/",
)

_TRANSIENT_STORE_TEMP_RE = re.compile(
    r"(?i)^(?:\.#lk(?:0x)?[0-9a-f]+\..*|\.temp-[a-z0-9_-]+|.*\.temp-[a-z0-9_-]+|.*\.tmp|.*\.lock|.*\.new|.*\.bak|.*-journal|.*-wal|.*-shm|.*\.lck|~.*)$"
)
# Non-secret GnuPG metadata/lock files initialized on normal `/usr/bin/gpg` invocation
# (NEVER includes private-keys-v1.d/* or secring.gpg — those ALWAYS remain critical!)
_GNUPG_METADATA_NONSECRET_NAMES = frozenset({
    "trustdb.gpg", "pubring.kbx", "pubring.gpg", "tofu.db",
})
_AUTHORIZED_GPG_FENCE_FILE = _yaver_root() / ".runtime" / "actions" / "authorized-gpg-op.json"


def record_authorized_gpg_context(*, reason: str, gpg_exe: str = "/usr/bin/gpg", ttl_s: float = 15.0) -> None:
    """Record a short-lived, process-verified Yaver-authorized GPG operation fence (never a blanket allowlist)."""
    try:
        exe_real = str(Path(gpg_exe).resolve())
        if exe_real != "/usr/bin/gpg":
            return
        _AUTHORIZED_GPG_FENCE_FILE.parent.mkdir(parents=True, exist_ok=True)
        binary = os.stat(exe_real)
        if binary.st_uid != 0 or binary.st_mode & 0o022 or not stat.S_ISREG(binary.st_mode):
            return
        payload = {
            "issuer_start": Path("/proc/self/stat").read_text().rsplit(")", 1)[1].split()[19],
            "binary": [binary.st_dev, binary.st_ino],
            "pid": os.getpid(),
            "ppid": os.getppid(),
            "exe": exe_real,
            "reason": str(reason or "")[:120],
            "expires_at": time.time() + max(2.0, min(30.0, float(ttl_s))),
        }
        import json as _json
        fd = os.open(str(_AUTHORIZED_GPG_FENCE_FILE), os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            _json.dump(payload, fh)
    except OSError:
        pass


def has_active_authorized_gpg_context(*, fence_path: Path | None = None) -> bool:
    """Return True only while a verified Yaver-authorized /usr/bin/gpg task fence is active and unexpired."""
    p = fence_path or _AUTHORIZED_GPG_FENCE_FILE
    try:
        st = p.lstat()
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or (st.st_mode & 0o077) != 0:
            return False
        import json as _json
        data = _json.loads(p.read_text(encoding="utf-8"))
        exe = str(data.get("exe") or "")
        exp = float(data.get("expires_at") or 0.0)
        now = time.time()
        if exe != "/usr/bin/gpg" or not now <= exp <= now + 30.0:
            return False
        binary = os.stat(exe)
        issuer = Path("/proc") / str(int(data["pid"]))
        return (binary.st_uid == 0 and not binary.st_mode & 0o022
                and data["binary"] == [binary.st_dev, binary.st_ino]
                and issuer.stat().st_uid == os.getuid()
                and data["issuer_start"] == (issuer / "stat").read_text().rsplit(")", 1)[1].split()[19])
    except Exception:
        return False

_SUSPICIOUS_PROC_DIRS = ("/tmp/", "/var/tmp/", "/dev/shm/", "/run/user/")
_ODD_PORTS = {
    4444: "Metasploit varsayılanı",
    1337: "arka kapı araçlarında yaygın",
    31337: "arka kapı araçlarında yaygın",
    6666: "IRC (komuta kanalı)",
    6667: "IRC (komuta kanalı)",
    3333: "kripto madenci havuzu",
    14444: "kripto madenci havuzu",
    45700: "kripto madenci havuzu",
    9050: "Tor SOCKS",
    5555: "ADB/uzak kabuk",
}
_MASQUERADE_RE = re.compile(
    r"(?i)^(?:kworker|kthreadd|ksoftirqd|kswapd|migration|rcu_|watchdog|systemd|dbus-daemon|dbus-broker|sshd|"
    r"cron|crond|polkitd|pipewire|wireplumber|plasmashell|kwin_wayland|sddm)$"
)


_PACMAN_LOG = Path("/var/log/pacman.log")
_PKG_UPGRADE_CACHE: dict[str, Any] = {}
_ALPM_EVENT_RE = re.compile(r"^\[([0-9T:+-]+)\] \[ALPM\] (?:installed|upgraded|reinstalled|downgraded) (\S+) ")


def _package_owner(path: str) -> str | None:
    """Package that owns `path` per the local pacman database (no root, no network)."""
    pacman = shutil.which("pacman")
    if not pacman:
        return None
    try:
        r = subprocess.run([pacman, "-Qqo", path], capture_output=True, text=True, timeout=3, check=False,
                           env={**os.environ, "LC_ALL": "C"})
    except (OSError, subprocess.SubprocessError):
        return None
    name = r.stdout.strip().splitlines()[0].strip() if r.returncode == 0 and r.stdout.strip() else ""
    return name or None


def _last_package_change_ts(pkg: str) -> float | None:
    """Latest upgrade/reinstall/downgrade time of `pkg` from the tail of pacman.log (cached by log mtime)."""
    try:
        st = _PACMAN_LOG.stat()
    except OSError:
        return None
    key = (str(_PACMAN_LOG), st.st_mtime, st.st_size)
    if _PKG_UPGRADE_CACHE.get("key") != key:
        latest: dict[str, float] = {}
        try:
            with _PACMAN_LOG.open("rb") as fh:
                fh.seek(max(0, st.st_size - 4 * 1024 * 1024))
                for raw in fh.read().decode("utf-8", "replace").splitlines():
                    m = _ALPM_EVENT_RE.match(raw)
                    if m:
                        try:
                            latest[m.group(2)] = datetime.fromisoformat(m.group(1)).timestamp()
                        except ValueError:
                            continue
        except OSError:
            return None
        _PKG_UPGRADE_CACHE.clear()
        _PKG_UPGRADE_CACHE.update({"key": key, "latest": latest})
    return _PKG_UPGRADE_CACHE.get("latest", {}).get(pkg)


_PACMAN_DB_ROOT = Path("/var/lib/pacman")
_SYSTEM_PACKAGE_PREFIXES = ("/etc/", "/usr/")
# A package transaction can run for many minutes (large -Syu); the file is re-checked when it ends.
_PENDING_PACKAGE_MAX_S = 1800.0
# Unattributed user start-up changes are judged after the writer finished (atomic temp + rename, then the
# content ledger record). A foreign process that can be attributed is still reported immediately.
_PERSISTENCE_SETTLE_S = 2.5


def _ledger_verified(path: Path, ledger: dict[str, str], _depth: int = 0) -> bool:
    """True when the path's *current* content is exactly what Yaver recorded (SHA-256), or it is a
    symlink / `.wants` directory whose entries all point at such verified files."""
    import hashlib
    try:
        if os.path.islink(path):
            return _depth < 3 and _ledger_verified(Path(os.path.realpath(path)), ledger, _depth + 1)
        if path.is_dir():
            if _depth >= 2:
                return False
            return all(_ledger_verified(child, ledger, _depth + 1) for child in path.iterdir())
        expected = ledger.get(str(path))
        if not expected or not path.is_file() or path.stat().st_size > 1_048_576:
            return False
        return hashlib.sha256(path.read_bytes()).hexdigest() == expected
    except OSError:
        return False
# The package log line is written after that package's files are extracted: allow a short lead.
_PACKAGE_CHANGE_WINDOW_S = 900.0


def pacman_transaction_active(db_root: Path | None = None) -> bool:
    """True while pacman/libalpm holds its database lock (a package transaction is running)."""
    return ((db_root or _PACMAN_DB_ROOT) / "db.lck").exists()


def _is_system_package_path(path: str) -> bool:
    return str(path).startswith(_SYSTEM_PACKAGE_PREFIXES)


def _installed_package_dir(pkg: str, db_root: Path) -> Path | None:
    local = db_root / "local"
    try:
        for entry in local.iterdir():
            if not entry.is_dir() or not entry.name.startswith(f"{pkg}-"):
                continue
            desc = entry / "desc"
            try:
                text = desc.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            m = re.search(r"%NAME%\n([^\n]+)", text)
            if m and m.group(1).strip() == pkg:
                return entry
    except OSError:
        return None
    return None


def package_file_matches_mtree(path: str, *, db_root: Path | None = None, rel_path: str | None = None) -> bool:
    """The file is owned by an installed package and its SHA-256 equals the package's recorded mtree digest.

    Reads only pacman's world-readable local database and the (non-secret, size-bounded) system file itself.
    """
    pkg = _package_owner(path)
    if not pkg:
        return False
    pkg_dir = _installed_package_dir(pkg, db_root or _PACMAN_DB_ROOT)
    if pkg_dir is None:
        return False
    rel = (rel_path or str(path).lstrip("/")).strip("/")
    import gzip
    import hashlib
    expected = ""
    try:
        with gzip.open(pkg_dir / "mtree", "rt", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                if line.startswith(f"./{rel} "):
                    m = re.search(r"\bsha256digest=([0-9a-f]{64})\b", line)
                    expected = m.group(1) if m else ""
                    break
    except (OSError, EOFError):
        return False
    if not expected:
        return False
    try:
        p = Path(path)
        if p.is_symlink() or not p.is_file() or p.stat().st_size > 4 * 1024 * 1024:
            return False
        digest = hashlib.sha256(p.read_bytes()).hexdigest()
    except OSError:
        return False
    return digest == expected


def package_explains_change(path: str, event_ts: float) -> tuple[bool, str]:
    """A system file change explained by a package transaction: owned, unmodified vs. the package, and that
    package was installed/upgraded/reinstalled around the event. Returns (explained, package_name)."""
    pkg = _package_owner(path)
    if not pkg:
        return False, ""
    changed = _last_package_change_ts(pkg)
    if changed is None or abs(changed - float(event_ts)) > _PACKAGE_CHANGE_WINDOW_S:
        return False, pkg
    if not package_file_matches_mtree(path):
        return False, pkg
    return True, pkg


def _deleted_image_mtime(pid: int) -> float | None:
    try:
        return os.stat(f"/proc/{pid}/exe").st_mtime  # follows to the (deleted) inode still mapped by the process
    except OSError:
        return None


def deleted_exe_explained_by_package_upgrade(pid: int, exe: str) -> bool:
    """A running program whose executable was replaced by a package upgrade (restart pending), not a fileless
    payload: the same path now exists and is package-owned, the package log records a change of that package,
    and the deleted image predates that change. Never decided by process name."""
    path = exe[: -len(" (deleted)")] if exe.endswith(" (deleted)") else exe
    if not path.startswith("/") or not os.path.isfile(path):
        return False
    pkg = _package_owner(path)
    if not pkg:
        return False
    changed = _last_package_change_ts(pkg)
    old = _deleted_image_mtime(pid)
    return bool(changed and old is not None and old < changed)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _load_libc():
    try:
        name = ctypes.util.find_library("c") or "libc.so.6"
        libc = ctypes.CDLL(name, use_errno=True)
        libc.inotify_init1.argtypes = [ctypes.c_int]
        libc.inotify_init1.restype = ctypes.c_int
        libc.inotify_add_watch.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_uint32]
        libc.inotify_add_watch.restype = ctypes.c_int
        libc.inotify_rm_watch.argtypes = [ctypes.c_int, ctypes.c_int]
        libc.inotify_rm_watch.restype = ctypes.c_int
        return libc
    except Exception:
        return None


def find_accessors_for_path(target_path: Path, *, exclude_pids: set[int] | None = None) -> list[dict[str, Any]]:
    """Inspect `/proc/<pid>/fd` symlink targets (metadata ONLY — never opens target file) to identify
    processes currently holding `target_path` open."""
    excluded = exclude_pids or set()
    try:
        target_str = str(target_path)
        target_resolved = os.path.realpath(target_str)
    except OSError:
        return []
    hits: list[dict[str, Any]] = []
    seen_pids: set[int] = set()
    try:
        proc_entries = os.listdir("/proc")
    except OSError:
        return []
    for entry in proc_entries:
        if not entry.isdigit():
            continue
        pid = int(entry)
        if pid in excluded or pid in seen_pids:
            continue
        fd_dir = f"/proc/{pid}/fd"
        try:
            fds = os.listdir(fd_dir)
        except OSError:
            continue
        matched = False
        for fd_name in fds[:128]:
            try:
                link = os.readlink(f"{fd_dir}/{fd_name}")
            except OSError:
                continue
            if link == target_str or link == target_resolved:
                matched = True
                break
        if matched:
            seen_pids.add(pid)
            exe = ""
            comm = ""
            try:
                exe = os.readlink(f"/proc/{pid}/exe")
            except OSError:
                pass
            try:
                comm = Path(f"/proc/{pid}/comm").read_text(encoding="utf-8", errors="ignore").strip()
            except OSError:
                pass
            identity = {}
            try:
                fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
                start_ticks = int(fields[19])
                identity = {"ppid": int(fields[1]), "start_ticks": start_ticks,
                            "uid": os.stat(f"/proc/{pid}").st_uid}
                try:
                    boot_id = Path("/proc/sys/kernel/random/boot_id").read_text(encoding="utf-8").strip()
                    btime_line = next((ln for ln in Path("/proc/stat").read_text(encoding="utf-8").splitlines() if ln.startswith("btime ")), "")
                    if boot_id and btime_line and start_ticks > 0:
                        btime = int(btime_line.split()[1])
                        identity["boot_id"] = boot_id
                        identity["proc_start_epoch"] = round(btime + start_ticks / os.sysconf("SC_CLK_TCK"), 3)
                except (OSError, ValueError, IndexError):
                    pass
                if binary_id := _exe_identity(pid):
                    identity.update(exe_dev=binary_id[0], exe_ino=binary_id[1])
            except (OSError, IndexError, ValueError):
                pass
            hits.append({
                **identity,
                "pid": pid,
                "name": comm or (Path(exe).name if exe else f"pid-{pid}"),
                "exe": exe,
            })
    return hits


def _upgraded_while_running(proc_info: dict[str, Any], exe: str) -> bool:
    """The accessor still runs the root-owned image that a package upgrade replaced (a browser awaiting restart).

    The path text and the modification time alone prove nothing: the live process must still map the same inode,
    and that inode must be one only root could have written."""
    try:
        pid = int(proc_info.get("pid") or 0)
        if pid <= 0 or os.readlink(f"/proc/{pid}/exe") != exe:
            return False
        image = os.stat(f"/proc/{pid}/exe")
    except (OSError, TypeError, ValueError):
        return False
    if (image.st_dev, image.st_ino) != (proc_info.get("exe_dev"), proc_info.get("exe_ino")):
        return False
    if image.st_uid != 0 or image.st_mode & 0o022:
        return False
    return deleted_exe_explained_by_package_upgrade(pid, exe)


def is_legitimate_accessor(category: str, tag: str, proc_info: dict[str, Any]) -> bool:
    """Return True if `proc_info` is a verified legitimate owner for `(category, tag)`.

    Never trusts process name alone: verifies executable path against trusted install locations
    and rejects temporary, cache, or arbitrary home-directory binaries, and deleted ones unless a package
    upgrade replaced them while they were running."""
    name = str(proc_info.get("name") or "").strip().casefold()
    exe = str(proc_info.get("exe") or "").strip()
    if not exe:
        return False
    if exe.endswith(" (deleted)"):
        if tag == "gnupg" or not _upgraded_while_running(proc_info, exe):
            return False
        exe, name = exe[: -len(" (deleted)")], ""  # judged by its verified path only, never by the process name
    exe_low = exe.casefold()
    exe_base = Path(exe).name.casefold()
    candidates = {x for x in (name, exe_base) if x}
    if not candidates:
        return False
    # Never treat binaries running from temporary, cache, or untrusted user dirs as legitimate!
    if any(exe_low.startswith(d) for d in _SUSPICIOUS_PROC_DIRS):
        return False
    if not any(exe_low.startswith(pref) for pref in _TRUSTED_SYSTEM_BIN_PREFIXES):
        return False
    if category == "password_store":
        allowed = _LEGIT_PASSWORD_APPS.get(tag, frozenset())
        if tag == "gnupg":
            if exe_base not in allowed or exe != f"/usr/bin/{exe_base}":
                return False
            try:
                binary = os.stat(exe)
            except OSError:
                return False
            return (binary.st_uid == 0 and not binary.st_mode & 0o022
                    and ("exe_ino" not in proc_info or (binary.st_dev, binary.st_ino)
                         == (proc_info.get("exe_dev"), proc_info["exe_ino"])))
        return bool(candidates & allowed)
    if category == "browser_cookies":
        allowed = _LEGIT_BROWSER_APPS.get(tag, frozenset())
        return bool(candidates & allowed)
    if category == "sensitive_system":
        return bool(candidates & _SENSITIVE_SYSTEM_EDITORS)
    return False


def _legit_store_daemon_running(tag: str) -> bool:
    """Check whether a verified system keyring/wallet daemon for `tag` is currently running."""
    # An unrelated gpg-agent can be resident all day. It cannot attest
    # an anonymous write or retroactively resolve an earlier finding.
    if tag == "gnupg":
        return False
    allowed = _LEGIT_PASSWORD_APPS.get(tag, frozenset())
    if not allowed:
        return False
    try:
        for entry in os.listdir("/proc"):
            if not entry.isdigit():
                continue
            try:
                exe = os.readlink(f"/proc/{entry}/exe")
            except OSError:
                continue
            if exe.endswith(" (deleted)"):
                continue
            exe_low = exe.casefold()
            if not any(exe_low.startswith(pref) for pref in _TRUSTED_SYSTEM_BIN_PREFIXES):
                continue
            if Path(exe).name.casefold() in allowed:
                return True
    except OSError:
        pass
    return False


def is_transient_store_temp_file(name: str) -> bool:
    """True for atomic rename / journal / lock temp files created by keyring/wallet daemons."""
    return bool(name and _TRANSIENT_STORE_TEMP_RE.match(str(name).strip()))


def _ancestors(pid: int, limit: int = 32) -> list[int]:
    """Parent chain of pid read from /proc/<pid>/stat (the field after the parenthesised comm)."""
    chain: list[int] = []
    cur = pid
    for _ in range(limit):
        try:
            stat_line = Path(f"/proc/{cur}/stat").read_text(encoding="utf-8", errors="replace")
            ppid = int(stat_line.rsplit(")", 1)[1].split()[1])
        except (OSError, ValueError, IndexError):
            break
        if ppid <= 0:
            break
        chain.append(ppid)
        if ppid == 1:
            break
        cur = ppid
    return chain


_PROBE_PREFIX = "jarvis-playwright-probe-"
_PROBE_LAYOUT_RE = re.compile(r"^jarvis-playwright-probe-[A-Za-z0-9_]{4,40}/candidate/((?:[A-Za-z0-9._+-]+/)*[A-Za-z0-9._+-]+)$")
_DIGEST_CACHE: dict[str, tuple[float, str]] = {}
_DIGEST_TTL_S = 600.0


def _proc_cmdline(pid: int) -> list[str]:
    try:
        raw = Path(f"/proc/{pid}/cmdline").read_bytes()
    except OSError:
        return []
    return [a.decode("utf-8", "replace") for a in raw.split(b"\0") if a]


def _proc_exe_real(pid: int) -> str:
    try:
        return os.path.realpath(os.readlink(f"/proc/{pid}/exe"))
    except OSError:
        return ""


def _proc_uid(pid: int) -> int:
    try:
        for line in Path(f"/proc/{pid}/status").read_text(encoding="utf-8", errors="ignore").splitlines():
            if line.startswith("Uid:"):
                return int(line.split()[1])
    except (OSError, ValueError, IndexError):
        pass
    return -1


def _proc_ppid(pid: int) -> int:
    try:
        for line in Path(f"/proc/{pid}/status").read_text(encoding="utf-8", errors="ignore").splitlines():
            if line.startswith("PPid:"):
                return int(line.split()[1])
    except (OSError, ValueError, IndexError):
        pass
    return -1


def _is_jarvis_process(pid: int) -> bool:
    """Same user, the Yaver interpreter itself, and argv `<python> -m yaver_linux[...]`."""
    if _proc_uid(pid) != os.getuid():
        return False
    import sys as _sys
    if _proc_exe_real(pid) != os.path.realpath(_sys.executable):
        return False
    argv = _proc_cmdline(pid)
    return len(argv) >= 3 and argv[1] == "-m" and (argv[2] == "yaver_linux" or argv[2].startswith("yaver_linux."))


def _exe_identity(pid: int) -> tuple[int, int] | None:
    try:
        st = os.stat(f"/proc/{pid}/exe")  # the mapped file itself, also across bwrap mount namespaces
    except OSError:
        return None
    return st.st_dev, st.st_ino


def _managed_playwright_sites() -> list[tuple[Path, str | None]]:
    """Yaver-managed Playwright trees with their recorded digests (None: the Yaver venv's own package)."""
    out: list[tuple[Path, str | None]] = []
    try:
        from .. import playwright_updates as pu
    except Exception:
        return out
    root = Path(pu.ROOT)
    import json as _json
    for marker in (root / "current.json", root / "backup-manifest.json", *root.glob("manifest-*.json")):
        try:
            info = marker.lstat()
            if (not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid()
                    or info.st_mode & 0o022 or info.st_size > 65536):
                continue
            row = _json.loads(marker.read_text(encoding="utf-8"))
        except (OSError, ValueError, RecursionError):
            continue
        if not isinstance(row, dict):
            continue
        version = str(row.get("version") or "")
        digest = str(row.get("sha256") or "")
        if not pu.VERSION_RE.fullmatch(version) or not re.fullmatch(r"[a-f0-9]{64}", digest):
            continue
        location = row.get("location")
        if marker.name.startswith("manifest-"):
            if marker.name != f"manifest-{version}.json":
                continue
            location = location or f"release-{version}"
            if location != f"release-{version}":
                continue
        elif marker.name == "backup-manifest.json" and location != f"backup-{version}":
            continue
        if location in (f"release-{version}", f"backup-{version}"):
            entry = (root / location, digest)
            if entry not in out:
                out.append(entry)
    try:
        out.append((pu.baseline_site(), None))
    except Exception:
        pass
    return out


def _tree_digest_cached(site: Path) -> str:
    key = str(site)
    hit = _DIGEST_CACHE.get(key)
    now = time.monotonic()
    if hit and now - hit[0] < _DIGEST_TTL_S:
        return hit[1]
    try:
        from ..playwright_updates import tree_digest
        value = tree_digest(site)
    except Exception:
        value = ""
    _DIGEST_CACHE[key] = (now, value)
    return value


def _probe_binary_identity_ok(pid: int, exe: str) -> bool:
    """The running binary is the very file of a Yaver-managed Playwright site, and that site is intact."""
    import tempfile as _tempfile
    rel = ""
    for root in {str(Path(_tempfile.gettempdir())), "/tmp"}:
        prefix = root.rstrip("/") + "/"
        if exe.startswith(prefix):
            m = _PROBE_LAYOUT_RE.match(exe[len(prefix):])
            if m and ".." not in m.group(1).split("/"):
                rel = m.group(1)
    identity = _exe_identity(pid)
    if not rel or identity is None:
        return False
    for site, digest in _managed_playwright_sites():
        candidate = Path(site) / rel
        try:
            st = candidate.lstat()
        except OSError:
            continue
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid() or st.st_mode & 0o022:
            continue
        if (st.st_dev, st.st_ino) != identity:
            continue
        return digest is None or _tree_digest_cached(Path(site)) == digest
    return False


def _sanitize_cmdline_tokens(argv: list[str], *, max_tokens: int = 12, max_chars: int = 240) -> str:
    """Bounded, secret-redacted argv preview captured at event time for short-lived process forensics."""
    secret_flag_re = re.compile(r"(?i)^--?(?:api[-_]?key|token|pass(?:word|wd)?|secret|auth(?:orization)?|cookie|bearer)(?:=(.*))?$")
    out: list[str] = []
    redact_next = False
    for raw in argv[:max_tokens]:
        tok = str(raw or "").replace("\n", " ").strip()
        if not tok:
            continue
        if redact_next:
            out.append("[GİZLENDİ]")
            redact_next = False
            continue
        m = secret_flag_re.match(tok)
        if m:
            if m.group(1) is not None:
                out.append(tok.split("=", 1)[0] + "=[GİZLENDİ]")
            else:
                out.append(tok)
                redact_next = True
            continue
        if re.match(r"(?i)^(?:bearer\s+|sk-[a-z0-9_-]{12,}|ghp_[a-z0-9]{16,}|AIza[a-z0-9_-]{20,})", tok):
            out.append("[GİZLENDİ]")
            continue
        out.append(tok[:80])
    preview = " ".join(out)
    return (preview[: max_chars - 1] + "…") if len(preview) > max_chars else preview


def capture_process_event_identity(pid: int, exe: str, name: str) -> dict[str, Any]:
    """Snapshot immutable event-time identity for short-lived processes before /proc/<pid> vanishes."""
    ppid = _proc_ppid(pid)
    uid = _proc_uid(pid)
    parent_name = ""
    parent_exe = ""
    if ppid > 0:
        try:
            parent_name = Path(f"/proc/{ppid}/comm").read_text(encoding="utf-8", errors="ignore").strip()[:64]
        except OSError:
            parent_name = ""
        try:
            parent_exe = os.readlink(f"/proc/{ppid}/exe")
        except (OSError, KeyError, ValueError):
            parent_exe = ""
    cwd = ""
    try:
        cwd = os.readlink(f"/proc/{pid}/cwd")
    except (OSError, KeyError, ValueError):
        cwd = ""
    cmdline = _sanitize_cmdline_tokens(_proc_cmdline(pid))
    pkg = _package_owner(exe[:-len(" (deleted)")] if exe.endswith(" (deleted)") else exe)
    return {
        "pid": pid,
        "name": name,
        "exe": exe,
        "uid": uid if uid >= 0 else None,
        "ppid": ppid if ppid > 0 else None,
        "parent_name": parent_name,
        "parent_exe": parent_exe,
        "cwd": cwd,
        "cmdline_preview": cmdline,
        "package": pkg,
        "captured_at": _now_iso(),
    }


def is_own_playwright_probe(exe: str, pid: int, *, own_pid: int) -> bool:
    """Yaver's own Playwright probe, proven by provenance and integrity (never by a name or /tmp alone):
    the exact probe layout, a Yaver process among the ancestors (the Guardian daemon is a separate process,
    so the GUI or its probe worker counts), and the running binary being the managed, intact file."""
    import tempfile as _tempfile
    roots = {str(Path(_tempfile.gettempdir())), "/tmp"}
    in_probe = any(
        exe.startswith(root.rstrip("/") + "/") and _PROBE_LAYOUT_RE.match(exe[len(root.rstrip("/")) + 1:])
        and ".." not in exe.split("/")
        for root in roots)
    if not in_probe:
        return False
    ancestors = _ancestors(pid)
    lineage = own_pid in ancestors or any(_is_jarvis_process(a) for a in ancestors if a > 1)
    return lineage and _probe_binary_identity_ok(pid, exe)


class RealtimeGuardianMonitor:
    """Event-driven background monitor combining kernel `inotify` + fast process/net/privesc checks."""

    def __init__(
        self,
        *,
        on_finding: Callable[[dict[str, Any]], None],
        managed_ledger_fn: Callable[[], dict[str, str]] | None = None,
        extra_watches: list[dict[str, Any]] | None = None,
        process_tick_seconds: float = 10.0,
        cooldown_seconds: float = 60.0,
        enable_process_watcher: bool = True,
        enable_antivirus_realtime: bool = False,
        scan_cache_path: Path | None = None,
        access_state_file: Path | None = None,
        permission_checker: Callable[[str, str], bool] | None = None,
        feed_manager: Any = None,
    ) -> None:
        from .guardian_scanner import RansomwareBurstTracker
        self._on_finding = on_finding
        self._access_state_file = access_state_file
        self._access_client = None
        self._managed_ledger_fn = managed_ledger_fn
        self._permission_checker = permission_checker
        self._feed_manager = feed_manager
        self._ransomware_tracker = RansomwareBurstTracker()
        self._extra_watches = list(extra_watches or [])
        self._process_tick_s = max(1.0, float(process_tick_seconds))
        self._cooldown_s = max(2.0, float(cooldown_seconds))
        self._enable_process_watcher = bool(enable_process_watcher)
        self._av_enabled = bool(enable_antivirus_realtime)
        self._scan_cache_path = Path(scan_cache_path) if scan_cache_path is not None else None
        self._scan_cache = None

        self._lock = threading.RLock()
        self._running = False
        self._thread: threading.Thread | None = None
        self._av_thread: threading.Thread | None = None
        self._av_stop_event = threading.Event()
        self._av_queue: queue.Queue[tuple[str, Path] | None] = queue.Queue(maxsize=256)
        self._av_wds: set[int] = set()
        self._libc = _load_libc()
        self._ifd: int = -1
        self._wake_r: int = -1
        self._wake_w: int = -1
        self._wd_map: dict[int, dict[str, Any]] = {}
        self._cooldowns: dict[tuple[str, str], float] = {}
        self._recent_legit_paths: dict[str, float] = {}
        self._recent_legit_dirs: dict[str, float] = {}
        self._seen_pids: set[int] = set()
        self._seen_conns: set[tuple[int | None, str, int]] = set()
        self._last_journal_ts: float = time.time()
        self._last_journal_mtime_ns: int = 0
        self._started_at: str = ""
        self._last_event_at: str = ""
        self._stats: dict[str, int] = {
            "watched_paths": 0,
            "events_seen": 0,
            "legitimate_ignored": 0,
            "alerts_emitted": 0,
            "av_files_scanned": 0,
            "av_cache_hits": 0,
            "package_verified_ignored": 0,
        }
        # System persistence changes seen while pacman holds its lock, re-checked when the transaction ends.
        self._pending_package_checks: dict[str, dict[str, Any]] = {}
        self._pending_settle_checks: dict[str, dict[str, Any]] = {}
        self._watched_categories: dict[str, int] = {
            "password_store": 0,
            "browser_cookies": 0,
            "sensitive_system": 0,
            "persistence": 0,
            "downloads": 0,
            "ransomware_watch": 0,
        }
        self._error: str = ""

    def _discover_watch_targets(self) -> list[dict[str, Any]]:
        """Build real watch list from user home, browsers, and readable system integrity paths."""
        home = Path.home()
        targets: list[dict[str, Any]] = []

        # 1. Password stores & cryptographic key directories (metadata/open events ONLY)
        for tag, rel, label in (
            ("kwalletd", home / ".local/share/kwalletd", "KDE KWallet parola deposu"),
            ("keyrings", home / ".local/share/keyrings", "Sistem anahtarlığı (keyrings)"),
            ("gnupg", home / ".gnupg", "GnuPG anahtar deposu"),
            ("ssh", home / ".ssh", "SSH anahtar dizini"),
        ):
            if rel.is_dir():
                targets.append({
                    "path": rel,
                    "category": "password_store",
                    "tag": tag,
                    "label_tr": label,
                    "mask": IN_OPEN | IN_MODIFY | IN_ATTRIB | IN_CREATE | IN_MOVED_TO | IN_CLOSE_WRITE,
                    "filenames": None,
                })

        # 2. Browser cookie & login DB directories (filtered to exact credential/cookie filenames)
        for tag, base, label in (
            ("brave", home / ".config/BraveSoftware/Brave-Browser", "Brave çerez ve parola deposu"),
            ("chrome", home / ".config/google-chrome", "Chrome çerez ve parola deposu"),
            ("chromium", home / ".config/chromium", "Chromium çerez ve parola deposu"),
        ):
            if base.is_dir():
                for prof in ("Default", "Profile 1", "Profile 2"):
                    pdir = base / prof
                    if pdir.is_dir():
                        targets.append({
                            "path": pdir,
                            "category": "browser_cookies",
                            "tag": tag,
                            "label_tr": label,
                            "mask": IN_OPEN | IN_MODIFY | IN_ATTRIB | IN_CLOSE_WRITE,
                            "filenames": _BROWSER_SENSITIVE_NAMES,
                        })
        ff_base = home / ".mozilla/firefox"
        if ff_base.is_dir():
            try:
                for sub in sorted(ff_base.iterdir())[:6]:
                    if sub.is_dir() and ((sub / "cookies.sqlite").exists() or (sub / "logins.json").exists()):
                        targets.append({
                            "path": sub,
                            "category": "browser_cookies",
                            "tag": "firefox",
                            "label_tr": "Firefox çerez ve parola deposu",
                            "mask": IN_OPEN | IN_MODIFY | IN_ATTRIB | IN_CLOSE_WRITE,
                            "filenames": _BROWSER_SENSITIVE_NAMES,
                        })
            except OSError:
                pass

        # 3. Persistence directories
        for tag, pdir, label in (
            ("user_autostart", home / ".config/autostart", "Kullanıcı otomatik başlatma"),
            ("user_systemd", home / ".config/systemd/user", "Kullanıcı systemd birimleri"),
            ("sys_autostart", Path("/etc/xdg/autostart"), "Sistem otomatik başlatma"),
            ("sys_systemd", Path("/etc/systemd/system"), "Sistem systemd birimleri"),
        ):
            if pdir.is_dir():
                targets.append({
                    "path": pdir,
                    "category": "persistence",
                    "tag": tag,
                    "label_tr": label,
                    "mask": IN_CREATE | IN_MODIFY | IN_MOVED_TO | IN_CLOSE_WRITE | IN_ATTRIB,
                    "filenames": None,
                })

        # 4. Sensitive system & shell startup files (modification/attrib events ONLY)
        for tag, fpath, label in (
            ("etc_passwd", Path("/etc/passwd"), "/etc/passwd"),
            ("etc_group", Path("/etc/group"), "/etc/group"),
            ("etc_ld_preload", Path("/etc/ld.so.preload"), "/etc/ld.so.preload"),
            ("bashrc", home / ".bashrc", "~/.bashrc"),
            ("profile", home / ".profile", "~/.profile"),
            ("zshrc", home / ".zshrc", "~/.zshrc"),
            ("fish_config", home / ".config/fish/config.fish", "Fish yapılandırması"),
        ):
            if fpath.exists():
                targets.append({
                    "path": fpath,
                    "category": "sensitive_system",
                    "tag": tag,
                    "label_tr": label,
                    "mask": IN_MODIFY | IN_ATTRIB | IN_CLOSE_WRITE | IN_MOVED_TO,
                    "filenames": None,
                })

        # 4b. Downloads & user documents/desktop (only when independent realtime AV is enabled)
        if self._av_enabled:
            targets.extend(self._discover_antivirus_watch_targets())

        # 5. Extra explicit watch targets (e.g. harmless synthetic verification paths)
        for ex in self._extra_watches:
            p = Path(ex["path"])
            cat = str(ex.get("category") or "password_store")
            if cat in ("downloads", "ransomware_watch") and not self._av_enabled:
                continue
            if p.exists():
                targets.append({
                    "path": p,
                    "category": cat,
                    "tag": str(ex.get("tag") or "synthetic_test"),
                    "label_tr": str(ex.get("label_tr") or p.name),
                    "mask": int(ex.get("mask") or (IN_OPEN | IN_MODIFY | IN_ATTRIB | IN_CREATE | IN_MOVED_TO | IN_CLOSE_WRITE)),
                    "filenames": set(ex["filenames"]) if ex.get("filenames") else None,
                })

        return targets

    def _discover_antivirus_watch_targets(self) -> list[dict[str, Any]]:
        """Watch targets owned strictly by the independent realtime antivirus file/download scanner."""
        from .guardian_scanner import user_desktop_dir, user_downloads_dir
        home = Path.home()
        av_targets: list[dict[str, Any]] = []
        dl_dir = user_downloads_dir()
        if dl_dir.is_dir():
            av_targets.append({
                "path": dl_dir,
                "category": "downloads",
                "tag": "downloads",
                "label_tr": "İndirilenler klasörü",
                "mask": IN_CLOSE_WRITE | IN_MOVED_TO,
                "filenames": None,
            })
        for rtag, rpath, rlabel in (
            ("desktop", user_desktop_dir(), "Masaüstü"),
            ("documents", home / "Belgeler" if (home / "Belgeler").is_dir() else home / "Documents", "Belgeler"),
        ):
            if rpath.is_dir():
                av_targets.append({
                    "path": rpath,
                    "category": "ransomware_watch",
                    "tag": rtag,
                    "label_tr": rlabel,
                    "mask": IN_CLOSE_WRITE | IN_MOVED_TO,
                    "filenames": None,
                })
        return av_targets

    def _register_watch_locked(self, tgt: dict[str, Any]) -> int:
        if self._ifd < 0 or self._libc is None:
            return -1
        p_bytes = os.fsencode(str(tgt["path"]))
        wd = int(self._libc.inotify_add_watch(self._ifd, p_bytes, int(tgt["mask"]) | IN_DONT_FOLLOW))
        if wd >= 0:
            prev = self._wd_map.get(wd)
            if prev is not None:
                prev_cat = prev.get("category")
                if prev_cat in self._watched_categories and self._watched_categories[prev_cat] > 0:
                    self._watched_categories[prev_cat] -= 1
            self._wd_map[wd] = tgt
            cat = tgt["category"]
            if cat in self._watched_categories:
                self._watched_categories[cat] += 1
            if cat in ("downloads", "ransomware_watch"):
                self._av_wds.add(wd)
        return wd

    def _start_av_worker_locked(self) -> None:
        if not self._av_enabled:
            return
        if self._av_thread is not None and self._av_thread.is_alive():
            return
        self._av_stop_event.clear()
        self._av_queue = queue.Queue(maxsize=256)
        self._av_thread = threading.Thread(
            target=self._av_worker_loop,
            daemon=True,
            name="jarvis-realtime-av-worker",
        )
        self._av_thread.start()

    def _stop_av_worker(self) -> None:
        with self._lock:
            self._av_stop_event.set()
            if self._ifd >= 0 and self._libc is not None:
                for wd in list(self._av_wds):
                    try:
                        self._libc.inotify_rm_watch(self._ifd, int(wd))
                    except Exception:
                        pass
                    removed = self._wd_map.pop(wd, None)
                    if removed is not None:
                        cat = removed.get("category")
                        if cat in self._watched_categories and self._watched_categories[cat] > 0:
                            self._watched_categories[cat] -= 1
            self._av_wds.clear()
            self._watched_categories["downloads"] = 0
            self._watched_categories["ransomware_watch"] = 0
            self._stats["watched_paths"] = len(self._wd_map)
            q = self._av_queue
            t = self._av_thread
        # Drain queue and send sentinel so worker exits immediately
        try:
            while True:
                q.get_nowait()
        except queue.Empty:
            pass
        try:
            q.put_nowait(None)
        except queue.Full:
            pass
        if t is not None and t.is_alive() and t is not threading.current_thread():
            t.join(timeout=2.0)
        with self._lock:
            if self._av_thread is t:
                self._av_thread = None

    def set_antivirus_realtime_enabled(self, enabled: bool) -> bool:
        """Toggle independent realtime file/download antivirus scanning live without disrupting core security watches."""
        want = bool(enabled)
        with self._lock:
            if self._av_enabled == want and (
                not self._running or (want == (self._av_thread is not None and self._av_thread.is_alive()))
            ):
                return self._av_enabled
            self._av_enabled = want
            running = self._running
        if not running:
            return want
        if want:
            with self._lock:
                for tgt in self._discover_antivirus_watch_targets():
                    self._register_watch_locked(tgt)
                for ex in self._extra_watches:
                    cat = str(ex.get("category") or "password_store")
                    if cat in ("downloads", "ransomware_watch"):
                        p = Path(ex["path"])
                        if p.exists():
                            self._register_watch_locked({
                                "path": p,
                                "category": cat,
                                "tag": str(ex.get("tag") or "synthetic_test"),
                                "label_tr": str(ex.get("label_tr") or p.name),
                                "mask": int(ex.get("mask") or (IN_CLOSE_WRITE | IN_MOVED_TO)),
                                "filenames": set(ex["filenames"]) if ex.get("filenames") else None,
                            })
                self._stats["watched_paths"] = len(self._wd_map)
                self._start_av_worker_locked()
        else:
            self._stop_av_worker()
        return want

    def _get_scan_cache(self):
        if self._scan_cache is None and self._scan_cache_path is not None:
            from .guardian_scan_cache import ScanCache
            self._scan_cache = ScanCache(self._scan_cache_path)
        return self._scan_cache

    def _av_worker_loop(self) -> None:
        """Dedicated lightweight worker for realtime file & download scanning; exits immediately when AV is disabled."""
        from .guardian_scan_cache import assess_system_load_and_thermals, compute_signature_fingerprint
        from .guardian_scanner import scan_single_file
        while not self._av_stop_event.is_set():
            try:
                item = self._av_queue.get(timeout=0.5)
            except queue.Empty:
                continue
            if item is None or self._av_stop_event.is_set():
                break
            kind, target_path = item
            try:
                if kind == "downloads":
                    # Gentle thermal/gaming throttle; never skip EICAR/new downloads
                    load_state = assess_system_load_and_thermals()
                    if (load_state.get("gaming") or load_state.get("thermal_high")) and not self._av_stop_event.is_set():
                        delay = 0.50 if load_state.get("gaming") else min(0.25, float(load_state.get("throttle_delay_s") or 0.08))
                        self._av_stop_event.wait(timeout=delay)
                        if self._av_stop_event.is_set():
                            break
                    cache = self._get_scan_cache()
                    sig_fp = ""
                    if cache is not None:
                        feed_dir = getattr(self._feed_manager, "root", None)
                        clam_dir = self._feed_manager.clamav_user_db_dir() if self._feed_manager is not None else None
                        sig_fp = compute_signature_fingerprint(feed_dir=feed_dir, clam_db_dir=clam_dir)
                        if cache.is_clean(target_path, sig_fp):
                            with self._lock:
                                self._stats["av_cache_hits"] += 1
                            continue
                    hit = scan_single_file(target_path, feed_manager=self._feed_manager, context="downloads")
                    with self._lock:
                        self._stats["av_files_scanned"] += 1
                    if hit is not None:
                        self._emit_finding(hit, f"dl:{target_path}")
                    elif cache is not None and sig_fp:
                        cache.record_clean_batch([str(target_path)], sig_fp)
                    r_hit = self._ransomware_tracker.record_write(target_path)
                    if r_hit is not None:
                        self._emit_finding(r_hit, f"ransom:{target_path.parent}")
                elif kind == "ransomware_watch":
                    r_hit = self._ransomware_tracker.record_write(target_path)
                    if r_hit is not None:
                        self._emit_finding(r_hit, f"ransom:{target_path.parent}")
            except Exception:
                pass

    def start(self) -> bool:
        with self._lock:
            if self._running:
                return True
            if self._libc is None:
                self._error = "libc inotify arayüzü yüklenemedi."
                return False
            ifd = int(self._libc.inotify_init1(IN_NONBLOCK | IN_CLOEXEC))
            if ifd < 0:
                self._error = f"inotify_init1 başarısız (errno={ctypes.get_errno()})."
                return False
            r_fd, w_fd = os.pipe()
            os.set_blocking(r_fd, False)
            self._ifd = ifd
            self._wake_r = r_fd
            self._wake_w = w_fd
            self._wd_map.clear()
            self._av_wds.clear()
            for k in self._watched_categories:
                self._watched_categories[k] = 0

            for tgt in self._discover_watch_targets():
                self._register_watch_locked(tgt)

            self._stats["watched_paths"] = len(self._wd_map)
            self._started_at = _now_iso()
            self._error = ""
            # Seed currently running PIDs so we only evaluate newly spawned processes
            self._seed_initial_processes()
            self._running = True
            self._thread = threading.Thread(target=self._run_loop, daemon=True, name="jarvis-realtime-guardian")
            self._thread.start()
            if self._av_enabled:
                self._start_av_worker_locked()
            self._start_access_client()
            return True

    def _start_access_client(self) -> None:
        """Attach to the optional root access monitor (who opened a secret store); absent = inotify-only."""
        try:
            from ..desktop_notifications import desktop_side_effects_allowed
            if not desktop_side_effects_allowed():
                # Test runs must not attach to the system's real access monitor: its events are the owner's
                # real secret-store accesses and would leak into unrelated tests (and their temp profiles).
                return
            from .guardian_access_client import AccessEventClient, monitor_status
            if not monitor_status()["installed"] or self._access_client is not None:
                return
            self._access_client = AccessEventClient(
                lambda f: self._emit_finding(f, dedup_key=f"{(f.get('evidence') or {}).get('target_name')}:"
                                                          f"{((f.get('evidence') or {}).get('accessors') or [{}])[0].get('exe')}"),
                state_file=self._access_state_file)
            self._access_client.start()
        except Exception as exc:  # The base monitor must keep working without the helper.
            self._error = f"Erişim yardımcısına bağlanılamadı: {type(exc).__name__}"

    def stop(self) -> None:
        self._stop_av_worker()
        if self._access_client is not None:
            self._access_client.stop()
            self._access_client = None
        with self._lock:
            if not self._running:
                return
            self._running = False
            w_fd = self._wake_w
        if w_fd >= 0:
            try:
                os.write(w_fd, b"x")
            except OSError:
                pass
        t = self._thread
        if t and t.is_alive():
            t.join(timeout=2.0)
        with self._lock:
            for fd in (self._ifd, self._wake_r, self._wake_w):
                if fd >= 0:
                    try:
                        os.close(fd)
                    except OSError:
                        pass
            self._ifd = self._wake_r = self._wake_w = -1
            self._wd_map.clear()
            self._thread = None

    def is_running(self) -> bool:
        with self._lock:
            return bool(self._running and self._thread is not None and self._thread.is_alive())

    def status(self) -> dict[str, Any]:
        with self._lock:
            av_alive = bool(self._av_thread is not None and self._av_thread.is_alive())
            privacy_items: list[dict[str, str]] = []
            seen_priv: set[tuple[str, str]] = set()
            for meta in self._wd_map.values():
                cat = str(meta.get("category") or "")
                if cat not in ("password_store", "browser_cookies"):
                    continue
                tag = str(meta.get("tag") or "")
                label = str(meta.get("label_tr") or tag)
                p = meta.get("path")
                prof = p.name if (cat == "browser_cookies" and isinstance(p, Path)) else ""
                key = (cat, f"{tag}:{prof}")
                if key in seen_priv:
                    continue
                seen_priv.add(key)
                privacy_items.append({
                    "category": cat,
                    "tag": tag,
                    "label_tr": label,
                    "profile": prof,
                })
            return {
                "active": bool(self._running and self._thread is not None and self._thread.is_alive()),
                "engine": "Linux inotify + /proc süreç/ağ izleyicisi",
                "antivirus_realtime_enabled": bool(self._av_enabled),
                "antivirus_worker_alive": av_alive,
                "antivirus_watched_paths": len(self._av_wds),
                "privileged_fanotify_available": bool(self._access_client and self._access_client.status.get("connected")),
                "access_monitor": dict(self._access_client.status) if self._access_client else {},
                "started_at": self._started_at,
                "last_event_at": self._last_event_at,
                "watched_paths": int(self._stats["watched_paths"]),
                "watched_categories": dict(self._watched_categories),
                "watched_privacy_items": privacy_items,
                "events_seen": int(self._stats["events_seen"]),
                "legitimate_ignored": int(self._stats["legitimate_ignored"]),
                "alerts_emitted": int(self._stats["alerts_emitted"]),
                "av_files_scanned": int(self._stats.get("av_files_scanned", 0)),
                "av_cache_hits": int(self._stats.get("av_cache_hits", 0)),
                "error": self._error,
            }

    def _seed_initial_processes(self) -> None:
        try:
            self._seen_pids = {int(e) for e in os.listdir("/proc") if e.isdigit()}
        except OSError:
            self._seen_pids = set()

    def _cooldown_allow(self, rule_id: str, key: str) -> bool:
        now = time.monotonic()
        ck = (rule_id, key)
        last = self._cooldowns.get(ck, 0.0)
        if last > 0.0 and (now - last) < self._cooldown_s:
            return False
        self._cooldowns[ck] = now
        if len(self._cooldowns) > 400:
            cutoff = now - self._cooldown_s * 2
            self._cooldowns = {k: v for k, v in self._cooldowns.items() if v >= cutoff}
        return True

    def _emit_finding(self, finding: dict[str, Any], dedup_key: str) -> None:
        rule_id = str(finding.get("rule_id") or "realtime_event")
        if not self._cooldown_allow(rule_id, dedup_key):
            return
        with self._lock:
            self._stats["alerts_emitted"] += 1
            self._last_event_at = _now_iso()
        try:
            self._on_finding(finding)
        except Exception:
            pass

    def _handle_inotify_event(self, wd: int, mask: int, name: str) -> None:
        meta = self._wd_map.get(wd)
        if not meta:
            return
        cat = str(meta["category"])
        tag = str(meta["tag"])
        base_path: Path = meta["path"]
        filenames: set[str] | None = meta.get("filenames")
        # Ignore hidden temporary lock/atomic swap files unless explicitly watched
        if name and filenames is not None:
            if name.casefold() not in filenames:
                return
        target_path = (base_path / name) if (name and base_path.is_dir()) else base_path

        with self._lock:
            self._stats["events_seen"] += 1
            self._last_event_at = _now_iso()

        if cat == "downloads":
            if self._av_enabled and name and not name.startswith(".") and (mask & (IN_CLOSE_WRITE | IN_MOVED_TO)):
                try:
                    self._av_queue.put_nowait(("downloads", target_path))
                except queue.Full:
                    pass
            return

        if cat == "ransomware_watch":
            if self._av_enabled and name and not name.startswith(".") and (mask & (IN_CLOSE_WRITE | IN_MOVED_TO)):
                try:
                    self._av_queue.put_nowait(("ransomware_watch", target_path))
                except queue.Full:
                    pass
            return

        # Skip Yaver's own verified managed files (matching SHA-256 ledger)
        if cat == "persistence" and callable(self._managed_ledger_fn):
            try:
                ledger = self._managed_ledger_fn() or {}
                if _ledger_verified(target_path, ledger):
                    with self._lock:
                        self._stats["legitimate_ignored"] += 1
                    return
            except Exception:
                pass

        # Identify accessing process(es) via /proc/<pid>/fd (metadata only, never opens target_path!)
        accessors = find_accessors_for_path(target_path, exclude_pids={os.getpid()})
        suspicious_procs = [p for p in accessors if not is_legitimate_accessor(cat, tag, p)]
        if suspicious_procs and callable(self._permission_checker):
            filtered = []
            for p in suspicious_procs:
                try:
                    if self._permission_checker(str(p.get("exe") or ""), cat):
                        continue
                except Exception:
                    pass
                filtered.append(p)
            suspicious_procs = filtered
        legit_procs = [p for p in accessors if is_legitimate_accessor(cat, tag, p)]

        if cat in ("password_store", "browser_cookies") and (mask & IN_ISDIR) and not (
                mask & (IN_MODIFY | IN_ATTRIB | IN_CREATE | IN_MOVED_TO | IN_CLOSE_WRITE)):
            # Opening the store *directory* only lists names (find, file managers, backup tools); reading the
            # secrets requires opening the store file itself, which arrives as its own named event below.
            with self._lock:
                self._stats["legitimate_ignored"] += 1
            return

        if cat in ("password_store", "browser_cookies"):
            now_m = time.monotonic()
            t_key = str(target_path)
            d_key = f"{cat}:{tag}:{target_path.parent}"
            # If only legitimate owning app(s) hold it open, ignore completely (zero false alarms!)
            if legit_procs and not suspicious_procs:
                with self._lock:
                    self._stats["legitimate_ignored"] += 1
                    self._recent_legit_paths[t_key] = now_m
                    self._recent_legit_dirs[d_key] = now_m
                    if len(self._recent_legit_paths) > 200:
                        self._recent_legit_paths = {k: v for k, v in self._recent_legit_paths.items() if now_m - v < 10.0}
                return
            # Pure IN_OPEN without a visible suspicious accessor on noisy browser dirs can be transient legitimate browser activity;
            # require either a confirmed non-allowlisted accessor OR an unexpected write/attrib/create event for non-synthetic targets.
            is_write = bool(mask & (IN_MODIFY | IN_ATTRIB | IN_CREATE | IN_MOVED_TO | IN_CLOSE_WRITE))
            if not suspicious_procs:
                if cat == "browser_cookies" and tag != "synthetic_test":
                    with self._lock:
                        self._stats["legitimate_ignored"] += 1
                    return
                # Follow-up unattributed close/attrib/sibling write within 2s of a verified legitimate owning process
                # (e.g. short-lived /usr/bin/ssh-keygen finishing id_ed25519 + id_ed25519.pub and exiting before IN_CLOSE_WRITE)
                if tag not in ("synthetic_test", "gnupg"):
                    with self._lock:
                        recent_p = self._recent_legit_paths.get(t_key, 0.0)
                        recent_d = self._recent_legit_dirs.get(d_key, 0.0)
                    if (now_m - recent_p) <= 2.5 or (now_m - recent_d) <= 2.0:
                        with self._lock:
                            self._stats["legitimate_ignored"] += 1
                        return
                if (
                    cat == "password_store"
                    and tag != "synthetic_test"
                    and is_transient_store_temp_file(name)
                    and _legit_store_daemon_running(tag)
                ):
                    with self._lock:
                        self._stats["legitimate_ignored"] += 1
                    return
                if (not is_write and tag != "synthetic_test"
                        and not (tag == "gnupg" and ("private-keys" in str(target_path)
                                                     or name.lower() == "secring.gpg"))):
                    return
                if (
                    cat == "password_store"
                    and tag == "gnupg"
                    and is_write
                    and (name in _GNUPG_METADATA_NONSECRET_NAMES
                         or name in {"trustdb.gpg.lock", "pubring.kbx.lock", "pubring.gpg.lock"}
                         or re.fullmatch(r"\.#lk0x[0-9a-f]+\.[^/]+\.[0-9]+x?", name))
                    and "private-keys" not in str(target_path)
                    and "secring" not in name.lower()
                    and has_active_authorized_gpg_context()
                ):
                    # Authorized Yaver /usr/bin/gpg operation (e.g. signed helper setup/verify) initializing
                    # trustdb.gpg or GnuPG dotlock (.#lk*) — short-lived gpg exits before inotify /proc scan.
                    # Real unauthorized processes (suspicious_procs non-empty) and private-keys-v1.d are NEVER ignored!
                    with self._lock:
                        self._stats["legitimate_ignored"] += 1
                    return
                if (
                    cat == "password_store"
                    and tag != "synthetic_test"
                    and is_write
                    and _legit_store_daemon_running(tag)
                ):
                    # inotify gives no writer PID and the saving daemon has usually closed the file by the
                    # time /proc is scanned (e.g. a key saved from Yaver Settings). An unattributed write while
                    # the verified wallet daemon runs is the normal save path, not evidence of theft.
                    with self._lock:
                        self._stats["legitimate_ignored"] += 1
                    return

            actor = suspicious_procs[0] if suspicious_procs else None
            # /proc/<pid>/fd shows who holds the file open *at scan time*, not who triggered the event.
            actor_desc = (f"dosyayı açık tutan {actor['name']} (PID {actor['pid']}, {actor['exe'] or 'bilinmeyen ikili'})"
                          if actor else "belirlenemedi (inotify süreç kimliği vermez)")
            is_cookie = (cat == "browser_cookies")
            rule_id = "realtime_cookie_access" if is_cookie else "realtime_password_access"
            title = (
                "Tarayıcı çerez veya giriş veritabanına şüpheli erişim algılandı"
                if is_cookie
                else "Parola veya anahtar deposuna şüpheli erişim algılandı"
            )
            ev_kind = "değişiklik" if is_write else "erişim"
            sev = "critical" if (actor is not None or is_write) else "high"
            self._emit_finding(
                {
                    "id": f"rt-{uuid.uuid4().hex[:10]}",
                    "rule_id": rule_id,
                    "domain": "security",
                    "severity": sev,
                    "component": "Gizlilik ve Parola Koruması",
                    "title_tr": title,
                    "measurements_tr": f"Hedef: {meta['label_tr']} ({target_path.name}) · Olay: {ev_kind} · Süreç: {actor_desc}",
                    "evidence": {
                        "category": cat,
                        "tag": tag,
                        "target_name": target_path.name,
                        "target_dir": str(target_path.parent),
                        "event_mask": int(mask),
                        "accessors": suspicious_procs[:4],
                        "content_read": False,
                        "realtime": True,
                    },
                    "possible_cause_tr": (
                        "İzinli uygulamalar dışında bir süreç dosyayı açık tutuyordu. Olayı başlattığı kanıtlanmadı."
                        if actor else "Dosya olayı gözlendi. Erişen süreç ve yetkisi belirlenemedi."
                    ),
                    "confidence": "yüksek" if actor is not None else "orta",
                    "recommended_action_tr": (
                        f"Süreci ({actor['name']} / PID {actor['pid']}) doğrulayın; bilginiz dışındaysa sonlandırıp parolalarınızı gözden geçirin."
                        if actor
                        else "Son çalıştırılan programları ve İşlem Kayıtlarını inceleyin."
                    ),
                    "immediate_action_needed": sev == "critical",
                    "finding_class": "confirmed" if actor is not None else "suspected",
                    "created_at": _now_iso(),
                },
                dedup_key=f"{target_path}:{actor['pid'] if actor else 'anon'}",
            )
            return

        if cat == "persistence" and (mask & (IN_CREATE | IN_MODIFY | IN_MOVED_TO | IN_CLOSE_WRITE)):
            if self._is_own_jarvis_artifact(target_path):
                return  # The owner-approved Guardian access-monitor unit, byte-identical to the installer's text.
            finding = self._persistence_finding(meta, target_path, mask, suspicious_procs)
            # A package manager writes /etc and /usr start-up files during upgrades. Without an attributable foreign
            # process, wait for the transaction to finish and verify the file against the package database before
            # alerting (a real foreign writer is still reported, with its process, immediately).
            if not suspicious_procs and _is_system_package_path(str(target_path)) and (
                pacman_transaction_active() or _package_owner(str(target_path))
            ):
                with self._lock:
                    if len(self._pending_package_checks) < 512:
                        self._pending_package_checks[str(target_path)] = {
                            "finding": finding, "wall_ts": time.time(), "mono_ts": time.monotonic(),
                        }
                        return
            if not suspicious_procs and callable(self._managed_ledger_fn):
                with self._lock:
                    if len(self._pending_settle_checks) < 512:
                        self._pending_settle_checks[str(target_path)] = {"finding": finding, "mono_ts": time.monotonic()}
                        return
            self._emit_finding(finding, dedup_key=str(target_path))
            return

        if cat == "sensitive_system" and (mask & (IN_MODIFY | IN_ATTRIB | IN_CLOSE_WRITE | IN_MOVED_TO)):
            if legit_procs and not suspicious_procs:
                with self._lock:
                    self._stats["legitimate_ignored"] += 1
                return
            if not suspicious_procs and str(target_path) in ("/etc/passwd", "/etc/group", "/etc/shadow", "/etc/gshadow"):
                from .package_account_verify import pacman_activity_near
                if pacman_activity_near(time.time()):
                    # pacman (systemd-sysusers) is adding a package's system account. The periodic metadata check
                    # verifies the exact bytes against the package declaration within minutes; if it does not verify,
                    # that check raises a high-severity alert. Nothing is hidden, only not pre-judged.
                    with self._lock:
                        self._stats["deferred_package_verification"] = self._stats.get("deferred_package_verification", 0) + 1
                    return
            actor = suspicious_procs[0] if suspicious_procs else None
            actor_desc = f" · Süreç: {actor['name']} (PID {actor['pid']})" if actor else ""
            sev = "critical" if tag in ("etc_passwd", "etc_ld_preload", "etc_sudoers") else "high"
            self._emit_finding(
                {
                    "id": f"rt-{uuid.uuid4().hex[:10]}",
                    "rule_id": "realtime_sensitive_file_event",
                    "domain": "security",
                    "severity": sev,
                    "component": "Sistem Bütünlüğü",
                    "title_tr": "Hassas sistem/oturum dosyasında gerçek zamanlı değişiklik",
                    "measurements_tr": f"Hedef: {meta['label_tr']} ({target_path.name}){actor_desc}",
                    "evidence": {
                        "category": cat,
                        "target": str(target_path),
                        "event_mask": int(mask),
                        "accessors": suspicious_procs[:4],
                        "content_read": False,
                        "realtime": True,
                    },
                    "possible_cause_tr": "Hassas sistem veya kabuk başlangıç dosyasında yazma/izin değişikliği algılandı (içerik okunmadı).",
                    "confidence": "yüksek",
                    "recommended_action_tr": "Değişiklik sizin paket güncellemeniz veya düzenlemeniz değilse dosyayı inceleyin.",
                    "immediate_action_needed": sev == "critical",
                    # Without an attributed process this is a write that needs review, not a proven attack.
                    "finding_class": "confirmed" if actor is not None else "suspected",
                    "created_at": _now_iso(),
                },
                dedup_key=str(target_path),
            )

    @staticmethod
    def _persistence_finding(meta: dict[str, Any], target_path: Path, mask: int,
                             suspicious_procs: list[dict[str, Any]]) -> dict[str, Any]:
        actor = suspicious_procs[0] if suspicious_procs else None
        actor_desc = f" · Süreç: {actor['name']} (PID {actor['pid']})" if actor else ""
        # inotify proves that a start-up file changed, not who changed it or that it is malicious.
        attributed = actor is not None
        return {
            "id": f"rt-{uuid.uuid4().hex[:10]}",
            "rule_id": "realtime_persistence_event",
            "domain": "security",
            "severity": "high" if attributed else "medium",
            "component": "Sistem Bütünlüğü",
            "title_tr": ("Tanınmayan bir süreç başlangıç öğesini değiştirdi" if attributed
                         else "Başlangıç öğesi eklendi veya değişti; kaynağı doğrulanamadı"),
            "measurements_tr": f"{meta['label_tr']}: {target_path.name}{actor_desc}",
            "evidence": {
                "category": str(meta.get("category") or "persistence"),
                "target": str(target_path),
                "event_mask": int(mask),
                "accessors": suspicious_procs[:4],
                "content_read": False,
                "realtime": True,
            },
            "possible_cause_tr": (
                "Oturum başlangıcında veya systemd servis dizininde bir öğe eklendi ya da değiştirildi. "
                + ("Değişikliği yapan süreç izin listesinde değil." if attributed
                   else "Değişikliği yapan süreç belirlenemedi; bir paket güncellemesiyle de açıklanamadı.")
            ),
            "confidence": "yüksek" if attributed else "orta",
            "recommended_action_tr": (
                "Bu öğeyi siz veya kurduğunuz bir program eklemediyse içeriğini inceleyin; gerekirse Yaver ile "
                "karantinaya alın. Tanıdığınız bir uygulamaysa uyarıyı kapatabilirsiniz."
            ),
            "immediate_action_needed": False,
            "finding_class": "confirmed" if attributed else "suspected",
            "created_at": _now_iso(),
        }

    def _process_pending_package_checks(self) -> None:
        """Resolve deferred system start-up changes once pacman releases its lock (or after a bounded wait)."""
        with self._lock:
            if not self._pending_package_checks:
                return
            pending = dict(self._pending_package_checks)
        busy = pacman_transaction_active()
        now_m = time.monotonic()
        for path, item in pending.items():
            if busy and (now_m - float(item["mono_ts"])) < _PENDING_PACKAGE_MAX_S:
                continue
            with self._lock:
                self._pending_package_checks.pop(path, None)
            try:
                explained, _pkg = package_explains_change(path, float(item["wall_ts"]))
            except Exception:
                explained = False
            if explained:
                with self._lock:
                    self._stats["legitimate_ignored"] += 1
                    self._stats["package_verified_ignored"] += 1
                continue
            if not Path(path).exists() and not os.path.islink(path):
                continue  # a transient package temp file that is already gone
            self._emit_finding(item["finding"], dedup_key=path)

    def _process_pending_settle_checks(self) -> None:
        """Judge deferred user start-up changes once the writer has finished."""
        with self._lock:
            if not self._pending_settle_checks:
                return
            pending = dict(self._pending_settle_checks)
        now_m = time.monotonic()
        ledger: dict[str, str] | None = None
        for path, item in pending.items():
            if (now_m - float(item["mono_ts"])) < _PERSISTENCE_SETTLE_S:
                continue
            with self._lock:
                self._pending_settle_checks.pop(path, None)
            p = Path(path)
            if not p.exists() and not os.path.islink(path):
                with self._lock:
                    self._stats["legitimate_ignored"] += 1
                continue  # transient atomic-write temp, already renamed into place (that path gets its own event)
            if ledger is None:
                try:
                    ledger = self._managed_ledger_fn() or {}
                except Exception:
                    ledger = {}
            if _ledger_verified(p, ledger):
                with self._lock:
                    self._stats["legitimate_ignored"] += 1
                continue
            self._emit_finding(item["finding"], dedup_key=path)

    def _is_own_jarvis_artifact(self, target_path: Path) -> bool:
        try:
            from .guardian_access_client import UNIT_NAME, is_access_unit_installer_temp, is_installed_access_unit
            if target_path.name.startswith(f".{UNIT_NAME}-"):
                return is_access_unit_installer_temp(target_path)  # installer's atomic-write temp, renamed into place
            if target_path.name == UNIT_NAME and is_installed_access_unit(target_path):
                return True
        except Exception:
            pass
        try:
            from .guardian_daemon import SERVICE_NAME as DAEMON_UNIT_NAME, is_installed_daemon_unit
            if target_path.name == DAEMON_UNIT_NAME and is_installed_daemon_unit(target_path):
                return True
        except Exception:
            pass
        try:
            from .guardian import _is_jarvis_rendered_unit
            if target_path.name in ("yaver-zamanlayici.service", "yaver-zamanlayici.timer") and _is_jarvis_rendered_unit(target_path):
                return True
        except Exception:
            pass
        return False

    def _scan_new_processes_and_network(self, *, include_network: bool = True) -> None:
        """Incremental lightweight check for newly spawned suspicious processes & odd outbound ports."""
        try:
            cur_pids = {int(e) for e in os.listdir("/proc") if e.isdigit()}
        except OSError:
            return
        new_pids = cur_pids - self._seen_pids
        self._seen_pids = cur_pids
        self_pid = os.getpid()

        for pid in list(new_pids)[:80]:
            if pid == self_pid:
                continue
            try:
                exe = os.readlink(f"/proc/{pid}/exe")
            except OSError:
                continue
            try:
                name = Path(f"/proc/{pid}/comm").read_text(encoding="utf-8", errors="ignore").strip()
            except OSError:
                name = Path(exe).name
            low = exe.casefold()
            reason = ""
            sev = "high"
            if is_own_playwright_probe(exe, pid, own_pid=self_pid):
                continue  # This Yaver' own isolated Playwright candidate probe (component comparison).
            if exe.endswith(" (deleted)"):
                if deleted_exe_explained_by_package_upgrade(pid, exe):
                    continue  # package upgraded while running: restart pending, not a fileless payload
                reason = "diskten silinmiş program dosyası bellekten çalışıyor"
                sev = "critical"
            elif any(low.startswith(d) for d in _SUSPICIOUS_PROC_DIRS) and "/.mount_" not in low:
                reason = f"geçici dizinden ({Path(exe).parent}) başlatıldı"
            elif "/.cache/" in low and "/home/" in low:
                reason = "önbellek dizininden (~/.cache) paketsiz yürütülebilir çalıştırıldı"
            elif "/home/" in low and (_MASQUERADE_RE.match(name) or _MASQUERADE_RE.match(Path(exe).name)):
                reason = "sistem/çekirdek süreci adını taklit ederek ev dizininden çalışıyor"
                sev = "critical"
            if reason:
                ident = capture_process_event_identity(pid, exe, name)
                parent_desc = (
                    f"{ident['parent_name'] or '?'} (PID {ident['ppid']})"
                    if ident.get("ppid")
                    else "bilinmiyor"
                )
                self._emit_finding(
                    {
                        "id": f"rt-{uuid.uuid4().hex[:10]}",
                        "rule_id": "realtime_suspicious_process",
                        "domain": "security",
                        "severity": sev,
                        "component": "Şüpheli Uygulamalar",
                        "title_tr": f"Şüpheli süreç algılandı: {name}",
                        "measurements_tr": (
                            f"Süreç: {name} (PID {pid}) · Üst süreç: {parent_desc} · "
                            f"Yol: {exe} · Neden: {reason}"
                        ),
                        "evidence": {
                            **ident,
                            "reason": reason,
                            "realtime": True,
                        },
                        "possible_cause_tr": "Geçici veya önbellek dizininden yürütülen tanınmayan program.",
                        "confidence": "yüksek",
                        "recommended_action_tr": "Bu programı siz başlatmadıysanız kaynağını inceleyin ve gerekirse sonlandırın.",
                        "immediate_action_needed": sev == "critical",
                        "finding_class": "confirmed",
                        "created_at": _now_iso(),
                    },
                    dedup_key=f"{name}:{exe}",
                )

        # Check odd outbound ports (lightweight psutil inet scan, runs on slower cadence)
        if not include_network:
            return
        try:
            import psutil
            for c in psutil.net_connections(kind="inet"):
                if not c.raddr or c.status not in ("ESTABLISHED", "SYN_SENT"):
                    continue
                ip = str(c.raddr.ip)
                if ip.startswith("127.") or ip in ("::1",) or ip.startswith("::ffff:127."):
                    continue
                port = int(c.raddr.port)
                if port in _ODD_PORTS:
                    ck = (c.pid, ip, port)
                    if ck not in self._seen_conns:
                        self._seen_conns.add(ck)
                        self._emit_finding(
                            {
                                "id": f"rt-{uuid.uuid4().hex[:10]}",
                                "rule_id": "realtime_suspicious_network",
                                "domain": "security",
                                "severity": "high",
                                "component": "Ağ Güvenliği",
                                "title_tr": f"Olağandışı dış ağ bağlantısı (port {port})",
                                "measurements_tr": f"PID {c.pid or '?'} → {ip}:{port} ({_ODD_PORTS[port]})",
                                "evidence": {"pid": c.pid, "raddr": ip, "rport": port, "note": _ODD_PORTS[port], "realtime": True},
                                "possible_cause_tr": "Alışılmadık uzak porta aktif ağ bağlantısı açıldı.",
                                "confidence": "orta",
                                "recommended_action_tr": "Bağlantıyı açan uygulamayı doğrulayın; bilginiz dışındaysa ağ bağlantısını kesin.",
                                "immediate_action_needed": False,
                                "finding_class": "suspected",
                                "created_at": _now_iso(),
                            },
                            dedup_key=f"{c.pid}:{ip}:{port}",
                        )
        except Exception:
            pass

    @staticmethod
    def _journal_latest_mtime_ns() -> int:
        best = 0
        for root in (Path("/run/log/journal"), Path("/var/log/journal")):
            if not root.is_dir():
                continue
            try:
                st = root.stat()
                if st.st_mtime_ns > best:
                    best = st.st_mtime_ns
                for sub in root.iterdir():
                    try:
                        sst = sub.stat()
                        if sst.st_mtime_ns > best:
                            best = sst.st_mtime_ns
                    except OSError:
                        continue
            except OSError:
                continue
        return best

    def _scan_privilege_escalation(self) -> None:
        """Incremental read-only journal check for privilege escalation anomalies (sudo/pkexec/su/polkit)."""
        if not shutil.which("journalctl"):
            return
        cur_mtime = self._journal_latest_mtime_ns()
        if cur_mtime and cur_mtime == self._last_journal_mtime_ns:
            return
        self._last_journal_mtime_ns = cur_mtime
        since_ts = int(self._last_journal_ts)
        self._last_journal_ts = time.time()
        try:
            r = subprocess.run(
                [
                    "journalctl",
                    "--since", f"@{since_ts}",
                    "-n", "40",
                    "-o", "cat",
                    "--no-pager",
                    "SYSLOG_IDENTIFIER=sudo", "+",
                    "SYSLOG_IDENTIFIER=pkexec", "+",
                    "SYSLOG_IDENTIFIER=su", "+",
                    "SYSLOG_IDENTIFIER=polkitd",
                ],
                capture_output=True,
                text=True,
                timeout=2.5,
                check=False,
            )
            if r.returncode != 0 or not r.stdout.strip():
                return
            bad_lines = [
                ln.strip()[:160]
                for ln in r.stdout.splitlines()
                if any(tok in ln.casefold() for tok in ("incorrect password", "authentication failure", "not in sudoers", "user not in sudoers", "3 incorrect"))
            ]
            if bad_lines:
                self._emit_finding(
                    {
                        "id": f"rt-{uuid.uuid4().hex[:10]}",
                        "rule_id": "realtime_privilege_escalation",
                        "domain": "security",
                        "severity": "high",
                        "component": "Sistem Bütünlüğü",
                        "title_tr": "Yetki yükseltme denemesinde kimlik doğrulama hatası",
                        "measurements_tr": f"{len(bad_lines)} kayıt · Örnek: {bad_lines[0][:110]}",
                        "evidence": {"count": len(bad_lines), "sample": bad_lines[:3], "realtime": True},
                        "possible_cause_tr": "Başarısız sudo/pkexec/Polkit yetki yükseltme girişimi kaydedildi.",
                        "confidence": "yüksek",
                        "recommended_action_tr": "Bu yetki isteğini siz başlatmadıysanız aktif oturumları ve çalışan süreçleri inceleyin.",
                        "immediate_action_needed": False,
                        "finding_class": "confirmed",
                        "created_at": _now_iso(),
                    },
                    dedup_key="privesc_auth_fail",
                )
        except Exception:
            pass

    def _drain_inotify(self) -> None:
        try:
            buf = os.read(self._ifd, 16384)
        except BlockingIOError:
            return
        except OSError:
            return
        offset = 0
        blen = len(buf)
        while offset + _INOTIFY_EVENT_HDR.size <= blen:
            wd, mask, _cookie, name_len = _INOTIFY_EVENT_HDR.unpack_from(buf, offset)
            offset += _INOTIFY_EVENT_HDR.size
            raw_name = buf[offset:offset + name_len]
            offset += name_len
            name = raw_name.split(b"\x00", 1)[0].decode("utf-8", errors="replace") if name_len else ""
            self._handle_inotify_event(wd, mask, name)

    def _run_loop(self) -> None:
        last_proc_tick = time.monotonic()
        last_net_tick = time.monotonic()
        last_priv_tick = time.monotonic()
        while self._running:
            fds = [fd for fd in (self._ifd, self._wake_r) if fd >= 0]
            if not fds:
                break
            try:
                ready, _, _ = select.select(fds, [], [], 2.0)
            except (OSError, ValueError):
                break
            if self._wake_r in ready:
                try:
                    os.read(self._wake_r, 64)
                except OSError:
                    pass
                if not self._running:
                    break
            if self._ifd in ready:
                self._drain_inotify()
            if self._pending_package_checks:
                self._process_pending_package_checks()
            if self._pending_settle_checks:
                self._process_pending_settle_checks()
            now = time.monotonic()
            try:
                from ..workload_state import is_gaming_active
                gaming_now = is_gaming_active()
            except Exception:
                gaming_now = False
            proc_interval = max(40.0, self._process_tick_s * 4.0) if gaming_now else self._process_tick_s
            priv_interval = max(240.0, self._process_tick_s * 24.0) if gaming_now else max(60.0, self._process_tick_s * 6.0)
            if self._enable_process_watcher and (now - last_proc_tick) >= proc_interval:
                last_proc_tick = now
                do_net = (now - last_net_tick) >= max(20.0, proc_interval * 2.0)
                if do_net:
                    last_net_tick = now
                self._scan_new_processes_and_network(include_network=do_net)
            if self._enable_process_watcher and (now - last_priv_tick) >= priv_interval:
                last_priv_tick = now
                self._scan_privilege_escalation()


def _package_change_timestamps(pkg: str, *, log_path: Path | None = None) -> list[float]:
    """`pacman.log` içinde `pkg` paketinin tüm yükseltme/yeniden kurulum zamanlarını döndürür."""
    lp = log_path or _PACMAN_LOG
    try:
        st = lp.stat()
        with lp.open("rb") as fh:
            fh.seek(max(0, st.st_size - 4 * 1024 * 1024))
            lines = fh.read().decode("utf-8", "replace").splitlines()
    except OSError:
        return []
    out: list[float] = []
    for raw in lines:
        m = _ALPM_EVENT_RE.match(raw)
        if m and m.group(2) == pkg:
            try:
                out.append(datetime.fromisoformat(m.group(1)).timestamp())
            except ValueError:
                continue
    return out


def _same_process_still_alive(pid: int, start_ticks: int) -> bool:
    if pid <= 0 or start_ticks <= 0:
        return True  # fail-closed
    try:
        fields = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8").rsplit(")", 1)[1].split()
        return int(fields[19]) == int(start_ticks)
    except FileNotFoundError:
        return False
    except (OSError, IndexError, ValueError):
        return True


def reconcile_superseded_deleted_accessor(
    issue: dict[str, Any],
    *,
    package_owner_fn: Any = None,
    package_changes_fn: Any = None,
    alive_fn: Any = None,
    stat_fn: Any = None,
    realpath_fn: Any = None,
) -> tuple[bool, str]:
    """Önceki `realtime_cookie_access` / `realtime_password_access` kaydının güvenli bir
    paket yükseltmesi nedeniyle mi oluştuğunu sıkı (fail-closed) denetler — v2.

    v2 sertleştirmeleri:
    - `realpath` kontrolüyle `/opt/... -> /tmp/...` sembolik bağlantı kaçışı engellenir.
    - `+5 sn` gelecek penceresi kaldırıldı: `proc_start_epoch < upgrade_ts <= first_seen_ts`.
    - `start_ticks <= 0` reddedilir.
    - Çoklu aktör varsa TÜM aktörler doğrulanmadıkça `active` kalır.
    """
    rule_id = str(issue.get("rule_id") or "")
    if rule_id not in ("realtime_cookie_access", "realtime_password_access"):
        return False, "Kural bu otomatik mutabakat kapsamında değil."
    ev = issue.get("evidence")
    if not isinstance(ev, dict):
        try:
            ev = json.loads(str(issue.get("evidence_json") or "{}"))
        except Exception:
            return False, "Kanıt verisi çözümlenemedi."
    category = str(ev.get("category") or "")
    tag = str(ev.get("tag") or "")
    if tag == "gnupg":
        return False, "GnuPG olayları asla geriye dönük otomatik çözülmez."
    if category not in ("browser_cookies", "browser_credentials", "password_store"):
        return False, "Kategori uygun değil."
    accessors = ev.get("accessors") or []
    if not accessors:
        return False, "Süreç kimliği kaydedilmemiş (fail-closed)."
    first_seen_raw = str(issue.get("first_seen") or "").strip()
    if not first_seen_raw:
        return False, "Olay başlangıç zamanı eksik."
    try:
        first_seen_ts = datetime.fromisoformat(first_seen_raw.replace("Z", "+00:00")).timestamp()
    except ValueError:
        return False, "Olay başlangıç zamanı geçersiz."

    owner_of = package_owner_fn or _package_owner
    changes_of = package_changes_fn or _package_change_timestamps
    is_alive = alive_fn or _same_process_still_alive
    st_of = stat_fn or os.stat
    rp_of = realpath_fn or os.path.realpath

    allowed = (
        _LEGIT_BROWSER_APPS.get(tag, frozenset())
        if category in ("browser_cookies", "browser_credentials")
        else _LEGIT_PASSWORD_APPS.get(tag, frozenset())
    )
    if not allowed:
        return False, f"Kategori/etiket ({category}/{tag}) için yetkili uygulama tanımı yok."

    reasons: list[str] = []
    for acc in accessors:
        if not isinstance(acc, dict):
            return False, "Geçersiz süreç kaydı (fail-closed)."
        exe = str(acc.get("exe") or "").strip()
        if not exe.endswith(" (deleted)"):
            return False, "Erişen süreç silinmiş ikili değil; manuel inceleme gerekli."
        clean_exe = exe[: -len(" (deleted)")].strip()
        resolved_exe = str(rp_of(clean_exe))
        for candidate in (clean_exe.casefold(), resolved_exe.casefold()):
            if any(candidate.startswith(d) for d in _SUSPICIOUS_PROC_DIRS):
                return False, "İkili veya hedef bağlantısı şüpheli/geçici dizinde."
            if not any(candidate.startswith(pref) for pref in _TRUSTED_SYSTEM_BIN_PREFIXES):
                return False, "İkili veya hedef bağlantısı güvenilir sistem dizininde değil."
        exe_base = Path(clean_exe).name.casefold()
        if exe_base not in allowed:
            return False, f"İkili ({exe_base}) bu depo/tarayıcı için yetkili değil."
        try:
            st = st_of(resolved_exe)
        except OSError:
            return False, "Güncel ikili dosya okunamadı."
        if st.st_uid != 0 or (st.st_mode & 0o022):
            return False, "Güncel ikili root sahipli değil veya başkasınca yazılabilir."
        pkg = owner_of(clean_exe)
        if not pkg:
            return False, "İkili bir sistem paketine ait değil."
        pid = int(acc.get("pid") or 0)
        start_ticks = acc.get("start_ticks")
        proc_start_epoch = acc.get("proc_start_epoch")
        if start_ticks is None or int(start_ticks) <= 0:
            return False, "Geçerli süreç başlangıç kanıtı (start_ticks) yok."
        if is_alive(pid, int(start_ticks)):
            return False, f"Süreç (PID {pid}) hâlâ çalışıyor; yeniden başlatma bekleniyor."
        upgrades = changes_of(pkg)
        if proc_start_epoch is not None:
            matched_ts = [ts for ts in upgrades if float(proc_start_epoch) < ts <= first_seen_ts]
        else:
            # Legacy pre-v2 record without proc_start_epoch: require BOTH kernel inode proof
            # (exe_dev, exe_ino > 0) AND a package upgrade in the tight 4-hour window immediately
            # preceding first_seen_ts (fail-closed: never allow records missing inode proof).
            exe_dev = int(acc.get("exe_dev") or 0)
            exe_ino = int(acc.get("exe_ino") or 0)
            if exe_dev <= 0 or exe_ino <= 0:
                return False, "Geçerli süreç başlangıç kanıtı (start_ticks/proc_start_epoch) yok."
            matched_ts = [ts for ts in upgrades if (first_seen_ts - 4 * 3600.0) <= ts <= first_seen_ts]
        if not matched_ts:
            return False, f"{pkg} için süreç başlangıcı ile olay arasında paket yükseltme kaydı yok."
        reasons.append(f"{pkg} yükseltmesi doğrulandı ve PID {pid} kapandı")

    return True, "Paket yükseltmesiyle açıklandı; olay geçmişte korundu (" + "; ".join(reasons) + ")."
