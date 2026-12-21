"""Unprivileged Yaver side of the Guardian access monitor (see actions/guardian_access_monitor.py).

- Builds the root-owned monitor's allow-list (paths only; nothing is read).
- Reads access events from the monitor's owner-only Unix socket and turns them into Guardian findings.
- A reader is judged by evidence, not by its process name: its executable must belong to an installed
  package (pacman ownership), and that package must be the one that owns the store's own application
  (e.g. the browser for its profile, the wallet daemon for the wallet). Anything else is reported.
"""
from __future__ import annotations
from ..paths import project_root as _yaver_root

import json
import os
from pathlib import Path
import socket
import subprocess
import threading
import time
import uuid
from typing import Any, Callable

SOCKET_PATH = Path("/run/yaver-muhafiz-erisim/events.sock")
CONFIG_PATH = Path("/etc/yaver-linux/guardian-access.json")
UNIT_NAME = "yaver-muhafiz-erisim.service"
MONITOR_PATH = Path("/usr/lib/yaver-linux/guardian-access-monitor")
# Verified root-owned legacy Jarvis coexistence paths (used read-only only when Yaver unit is not yet installed)
_LEGACY_SOCKET_PATH = Path("/run/jarvis-guardian-access/events.sock")
_LEGACY_UNIT_NAME = "jarvis-guardian-access.service"
_LEGACY_MONITOR_PATH = Path("/usr/lib/jarvis-linux/guardian-access-monitor")
_LEGACY_UNIT_PATH = Path("/etc/systemd/system") / _LEGACY_UNIT_NAME
# World-readable; the config directory may be root-only (pkexec umask), so it cannot decide installed-ness.
UNIT_PATH = Path("/etc/systemd/system") / UNIT_NAME
_INSTALLER = _yaver_root() / "tools" / "install_guardian_access_monitor.py"
_ROOT_UID = 0


def expected_unit_text() -> str:
    """UNIT_TEXT exactly as the owner-approved installer writes it (read with ast; the installer is not executed)."""
    import ast
    try:
        tree = ast.parse(_INSTALLER.read_text(encoding="utf-8"))
    except (OSError, SyntaxError, ValueError):
        return ""
    for node in tree.body:
        if (isinstance(node, ast.Assign) and len(node.targets) == 1 and getattr(node.targets[0], "id", "") == "UNIT_TEXT"
                and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str)):
            return node.value.value
    return ""


def is_installed_access_unit(path: Path | str) -> bool:
    """Provenance of Yaver' own access-monitor unit: the canonical path (or an enablement symlink to it), root-owned,
    not group/world-writable, and byte-identical to the installer's text. A name match alone never qualifies."""
    p = Path(path)
    try:
        if p != UNIT_PATH:
            if not (p.is_symlink() and p.name == UNIT_NAME and p.parent.name.endswith(".wants")
                    and Path(os.path.realpath(p)) == Path(os.path.realpath(UNIT_PATH))):
                return False
        unit = UNIT_PATH
        st = unit.lstat()
        import stat as _stat
        if not _stat.S_ISREG(st.st_mode) or st.st_uid != _ROOT_UID or st.st_mode & 0o022:
            return False
        expected = expected_unit_text()
        return bool(expected) and unit.read_text(encoding="utf-8") == expected
    except (OSError, UnicodeDecodeError):
        return False


def is_access_unit_installer_temp(path: Path | str, *, wait_s: float = 2.0) -> bool:
    """The installer's own atomic-write temp file (mkstemp prefix `.<unit>-`, 8 random chars) beside the canonical
    unit. It counts as ours only once it has been renamed away (a lingering file is judged normally) AND the final unit
    passes the full provenance check. systemd never loads such a name (`.service-xxxx` is no unit type)."""
    import re
    p = Path(path)
    if p.parent != UNIT_PATH.parent or not re.fullmatch(rf"\.{re.escape(UNIT_NAME)}-[A-Za-z0-9_]{{8}}", p.name):
        return False
    deadline = time.monotonic() + max(0.0, wait_s)
    while os.path.lexists(p):
        if time.monotonic() >= deadline:
            return False
        time.sleep(0.1)
    return is_installed_access_unit(UNIT_PATH)

_CHROMIUM_FILES = ["Login Data", "Login Data For Account", "Web Data", "Cookies"]
_FIREFOX_FILES = ["logins.json", "key4.db", "cookies.sqlite", "cert9.db"]
# Store -> binaries whose OWNING PACKAGES are the store's legitimate readers (resolved via pacman, not names).
_STORE_APPS: dict[str, tuple[str, ...]] = {
    # Login managers run pam_kwallet / pam_gnome_keyring in-process at login to unlock the wallet (Dec 7: a real
    # plasmalogin-helper read of kdewallet.salt at boot was reported as an unexpected reader).
    "kwallet": ("/usr/bin/kwalletd6", "/usr/bin/ksecretd", "/usr/bin/kwalletmanager5", "/usr/lib/kf6/kwallet-query",
                "/usr/lib/pam_kwallet_init", "/usr/lib/plasmalogin-helper", "/usr/lib/sddm/sddm-helper"),
    "keyrings": ("/usr/bin/gnome-keyring-daemon", "/usr/bin/seahorse", "/usr/lib/plasmalogin-helper",
                 "/usr/lib/sddm/sddm-helper"),
    "gnupg": ("/usr/bin/gpg", "/usr/bin/gpg-agent", "/usr/bin/pinentry"),
    "ssh": ("/usr/bin/ssh", "/usr/bin/git"),
    "brave": ("/opt/brave-bin/brave", "/usr/lib/brave-browser/brave", "/opt/brave.com/brave/brave"),
    "chrome": ("/opt/google/chrome/chrome",),
    "chromium": ("/usr/lib/chromium/chromium",),
    "firefox": ("/usr/lib/firefox/firefox",),
    "system": ("/usr/bin/unix_chkpwd", "/usr/bin/sudo", "/usr/bin/su", "/usr/bin/passwd", "/usr/bin/login",
               "/usr/lib/systemd/systemd", "/usr/bin/chage", "/usr/bin/plasmalogin", "/usr/bin/sddm",
               # Dec 7: PAM/account readers that open these files on every Polkit password, boot or upgrade.
               "/usr/lib/polkit-1/polkit-agent-helper-1", "/usr/lib/accounts-daemon", "/usr/bin/sshd",
               "/usr/bin/pacman", "/usr/bin/doas", "/usr/bin/crond"),
}


def build_access_config(owner_uid: int, home: Path) -> dict[str, Any]:
    targets: list[dict[str, Any]] = []

    def add(path: Path, category: str, label: str, names: list[str] | None = None) -> None:
        if path.exists():
            targets.append({"path": str(path), "category": category, "label": label, "names": names})

    add(home / ".local/share/kwalletd", "password_store", "kwallet")
    add(home / ".local/share/keyrings", "password_store", "keyrings")
    add(home / ".gnupg/private-keys-v1.d", "gpg_keys", "gnupg")
    add(home / ".ssh", "ssh_keys", "ssh")
    for tag, base in (("brave", home / ".config/BraveSoftware/Brave-Browser"),
                      ("chrome", home / ".config/google-chrome"), ("chromium", home / ".config/chromium")):
        if base.is_dir():
            for prof in sorted(p for p in base.iterdir() if p.is_dir() and (p.name == "Default" or p.name.startswith("Profile ")))[:6]:
                add(prof, "browser_credentials", tag, [n for n in _CHROMIUM_FILES if (prof / n).is_file()] or None)
                add(prof / "Network", "browser_credentials", tag, ["Cookies"] if (prof / "Network/Cookies").is_file() else None)
    ff = home / ".mozilla/firefox"
    if ff.is_dir():
        for prof in sorted(p for p in ff.iterdir() if p.is_dir() and (p / "cookies.sqlite").exists())[:6]:
            add(prof, "browser_credentials", "firefox", [n for n in _FIREFOX_FILES if (prof / n).is_file()])
    for f in ("/etc/shadow", "/etc/gshadow", "/etc/sudoers"):
        add(Path(f), "system_secrets", "system")
    # A directory entry with names=None means "every file in this small store"; a browser profile must never
    # be watched whole, so drop any browser entry that ended up without explicit names.
    targets = [t for t in targets if not (t["category"] == "browser_credentials" and not t["names"])]
    return {"owner_uid": int(owner_uid), "targets": targets}


# ---------------------------------------------------------------- package ownership (evidence, cached)

_OWNER_CACHE: dict[str, tuple[float, str | None]] = {}


def package_owner(path: str) -> str | None:
    """Installed package owning `path` (pacman database lookup; no file contents are read)."""
    if not path or not path.startswith("/"):
        return None
    now = time.monotonic()
    hit = _OWNER_CACHE.get(path)
    if hit and now - hit[0] < 600:
        return hit[1]
    owner = None
    try:
        r = subprocess.run(["pacman", "-Qqo", path], capture_output=True, text=True, timeout=5, check=False)
        if r.returncode == 0 and r.stdout.strip():
            owner = r.stdout.split()[0]
    except (OSError, subprocess.TimeoutExpired):
        owner = None
    _OWNER_CACHE[path] = (now, owner)
    return owner


def expected_packages(store: str, owner_fn: Callable[[str], str | None] = package_owner) -> set[str]:
    pkgs = set()
    for b in _STORE_APPS.get(store, ()):
        if os.path.exists(b):
            o = owner_fn(b)
            if o:
                pkgs.add(o)
    return pkgs


def is_test_probe_artifact(path: Path | str, proc: dict[str, Any] | None = None) -> bool:
    """Strictly NEVER exempt arbitrary filenames or external process cmdlines in production.

    An attacker could otherwise name a payload `jarvis-guardian-probe.txt` or pass `pytest`
    in argv to evade real-time protection. Test isolation is enforced architecturally via
    isolated temp profiles and `YAVER_DESKTOP_SIDE_EFFECTS=0` on the Guardian process itself.
    """
    _ = (path, proc)
    return False


def _proc_start_identity(pid: int) -> dict[str, Any]:
    """Read process start_ticks and epoch from /proc/<pid>/stat for fail-closed reconciliation."""
    if pid <= 0:
        return {}
    try:
        fields = Path(f"/proc/{pid}/stat").read_text(encoding="utf-8").rsplit(")", 1)[1].split()
        start_ticks = int(fields[19])
        clk = os.sysconf(os.sysconf_names["SC_CLK_TCK"])
        btime = 0.0
        for line in Path("/proc/stat").read_text(encoding="ascii", errors="ignore").splitlines():
            if line.startswith("btime "):
                btime = float(line.split()[1])
                break
        out: dict[str, Any] = {"start_ticks": start_ticks}
        if btime > 0.0 and clk > 0:
            out["proc_start_epoch"] = round(btime + (start_ticks / float(clk)), 3)
        st = os.stat(f"/proc/{pid}/exe")
        out["exe_dev"] = st.st_dev
        out["exe_ino"] = st.st_ino
        return out
    except (OSError, IndexError, ValueError, KeyError):
        return {}


def _fanotify_deleted_exe_upgraded_legit(
    proc: dict[str, Any],
    exe: str,
    store: str,
    *,
    owner_pkg: str | None,
    expected: set[str],
    upgraded_check_fn: Callable[[dict[str, Any], str], bool] | None = None,
) -> bool:
    """Fail-closed check for a browser/store binary upgraded by pacman while running.

    Never exempts GnuPG (`store == "gnupg"`), non-root binaries, writable binaries, or
    symlinks escaping trusted system directories.
    """
    if not exe.endswith(" (deleted)") or store == "gnupg":
        return False
    if not owner_pkg or owner_pkg not in expected:
        return False
    clean_exe = exe[: -len(" (deleted)")].strip()
    try:
        from .realtime_guardian import (
            _SUSPICIOUS_PROC_DIRS,
            _TRUSTED_SYSTEM_BIN_PREFIXES,
            _upgraded_while_running,
        )
    except Exception:
        return False
    resolved = os.path.realpath(clean_exe)
    for cand in (clean_exe.casefold(), resolved.casefold()):
        if any(cand.startswith(d) for d in _SUSPICIOUS_PROC_DIRS):
            return False
        if not any(cand.startswith(pref) for pref in _TRUSTED_SYSTEM_BIN_PREFIXES):
            return False
    try:
        st = os.stat(resolved)
    except OSError:
        return False
    if st.st_uid != 0 or (st.st_mode & 0o022):
        return False
    checker = upgraded_check_fn or _upgraded_while_running
    return bool(checker(proc, exe))


def evaluate_event(
    ev: dict[str, Any],
    *,
    owner_fn: Callable[[str], str | None] = package_owner,
    upgraded_check_fn: Callable[[dict[str, Any], str], bool] | None = None,
) -> dict[str, Any] | None:
    """Return a Guardian finding for an unexpected reader, or None when the store's own package opened it."""
    if ev.get("kind") != "open":
        return None
    proc = dict(ev.get("process") or {})
    target = Path(str(ev.get("path") or ""))
    if is_test_probe_artifact(target, proc):
        return None
    exe = str(proc.get("exe") or "")
    exe_clean = exe[:-len(" (deleted)")] if exe.endswith(" (deleted)") else exe
    store = str(ev.get("label") or "")
    cat = str(ev.get("category") or "")
    owner_pkg = owner_fn(exe_clean) if exe_clean else None
    expected = expected_packages(store, owner_fn)
    if owner_pkg and owner_pkg in expected and not exe.endswith(" (deleted)"):
        return None
    # Enrich process identity (start_ticks, proc_start_epoch, exe_dev/ino) once for fail-closed upgrade & reconciliation
    pid_int = 0
    try:
        pid_int = int(proc.get("pid") or 0)
    except (TypeError, ValueError):
        pid_int = 0
    if pid_int > 0 and ("start_ticks" not in proc or "exe_ino" not in proc):
        for k, v in _proc_start_identity(pid_int).items():
            proc.setdefault(k, v)
    if exe.endswith(" (deleted)") and _fanotify_deleted_exe_upgraded_legit(
        proc,
        exe,
        store,
        owner_pkg=owner_pkg,
        expected=expected,
        upgraded_check_fn=upgraded_check_fn,
    ):
        return None
    who = (f"{proc.get('comm') or '?'} (PID {proc.get('pid')}, {exe or 'yürütülebilir dosya okunamadı'})")
    if not exe and proc.get("gone"):
        verdict, sev = "Süreç çok kısa sürdüğü için programı belirlenemedi", "high"
    elif owner_pkg is None:
        verdict, sev = "Program hiçbir sistem paketine ait değil (ev dizini, /tmp veya elle kurulmuş)", "critical"
    else:
        verdict, sev = f"Paketli bir program ({owner_pkg}) ama bu deponun kendi uygulaması değil", "high"
    is_cookie = cat == "browser_credentials"
    rule_id = "realtime_cookie_access" if is_cookie else "realtime_password_access"
    unknown = not exe
    if unknown:
        # Nothing is known about the opener, so advice to terminate it or renew passwords would be a guess.
        cause = ("Açan süreç, kimliği okunamadan kapandı."
                 + (" Bu dosyaları yalnız root yetkili bir süreç açabilir (ör. sudo/pkexec ile çalışan bir komut)."
                    if cat == "system_secrets" else ""))
        advice = ("Bu sırada siz sudo/pkexec ile bir komut çalıştırdıysanız ya da bir yedekleme aracı çalıştıysa "
                  "uyarıyı kapatın. Tanımadığınız bir zamanda tekrar ederse İşlem Kayıtları'ndaki son komutları "
                  "inceleyin; tek başına bu kayıt parola değiştirmeyi gerektirmez.")
    else:
        cause = ("Bu depoyu yalnız kendi uygulamasının açması beklenir; açan programı doğrulayın "
                 "(dosya içeriği Yaver tarafından okunmadı).")
        advice = ("Programı tanıyorsanız bir kez izin verin veya uyarıyı kapatın; tanımıyorsanız sonlandırın, "
                  "Yaver ile inceleyip parolalarınızı ve oturumlarınızı yenileyin.")
    accessor_rec: dict[str, Any] = {
        "pid": proc.get("pid"),
        "name": proc.get("comm"),
        "exe": exe,
        "uid": proc.get("uid"),
        "package": owner_pkg,
    }
    if proc.get("start_ticks") is not None:
        accessor_rec["start_ticks"] = proc.get("start_ticks")
    if proc.get("proc_start_epoch") is not None:
        accessor_rec["proc_start_epoch"] = proc.get("proc_start_epoch")
    return {
        "id": f"rt-{uuid.uuid4().hex[:10]}",
        "rule_id": rule_id,
        "domain": "security",
        "severity": sev,
        "component": "Gizlilik ve Parola Koruması",
        "title_tr": ("Tarayıcı çerez/parola veritabanını beklenmeyen bir program açtı" if is_cookie
                     else "Parola veya anahtar deposunu beklenmeyen bir program açtı"),
        "measurements_tr": f"Hedef: {target.name or target} · Açan: {who} · Değerlendirme: {verdict}",
        "evidence": {
            "category": cat, "tag": store, "target_name": target.name, "target_dir": str(target.parent),
            "accessors": [accessor_rec],
            "expected_packages": sorted(expected), "source": "fanotify", "content_read": False, "realtime": True,
            **({"event_time_epoch": float(ev["time"])} if ev.get("time") else {}),
        },
        "possible_cause_tr": cause,
        "confidence": "düşük" if unknown else "yüksek",
        "recommended_action_tr": advice,
        "immediate_action_needed": sev == "critical",
    }


# ---------------------------------------------------------------- socket client

_MONITOR_SOURCE = Path(__file__).resolve().parents[1] / "actions" / "guardian_access_monitor.py"
_OUTDATED_CACHE: dict[tuple, bool] = {}


def installed_monitor_outdated() -> bool:
    """True when the installed (world-readable) helper zipapp carries a different monitor.py than this Yaver build.
    Read-only, no privilege; cached by both files' mtimes so the 3 s live refresh costs nothing."""
    import hashlib
    import zipfile
    try:
        sig = (MONITOR_PATH.stat().st_mtime_ns, _MONITOR_SOURCE.stat().st_mtime_ns, str(MONITOR_PATH))
    except OSError:
        return False
    if sig not in _OUTDATED_CACHE:
        try:
            with zipfile.ZipFile(MONITOR_PATH) as zf:
                installed = zf.read("jarvis_guardian_access/monitor.py")
            current = _MONITOR_SOURCE.read_bytes()
            _OUTDATED_CACHE.clear()
            _OUTDATED_CACHE[sig] = hashlib.sha256(installed).digest() != hashlib.sha256(current).digest()
        except (OSError, KeyError, zipfile.BadZipFile):
            return False
    return _OUTDATED_CACHE[sig]


def _verified_legacy_monitor_ready() -> tuple[bool, bool]:
    """Return (installed, active) for the root-owned legacy Jarvis access monitor without weakening checks."""
    import stat as _stat
    try:
        m_st = _LEGACY_MONITOR_PATH.lstat()
        u_st = _LEGACY_UNIT_PATH.lstat()
        installed = (
            _stat.S_ISREG(m_st.st_mode) and m_st.st_uid == _ROOT_UID and (m_st.st_mode & 0o022) == 0
            and _stat.S_ISREG(u_st.st_mode) and u_st.st_uid == _ROOT_UID and (u_st.st_mode & 0o022) == 0
        )
    except OSError:
        return False, False
    if not installed:
        return False, False
    try:
        s_st = _LEGACY_SOCKET_PATH.lstat()
        active = (
            _stat.S_ISSOCK(s_st.st_mode)
            and s_st.st_uid == os.getuid()
            and (s_st.st_mode & 0o077) == 0
        )
    except OSError:
        active = False
    return installed, active


def resolve_active_socket_path(preferred: Path = SOCKET_PATH) -> Path:
    """Return the active verified monitor socket (canonical Yaver first, verified root-owned legacy fallback)."""
    if preferred != SOCKET_PATH:
        return preferred
    if SOCKET_PATH.exists():
        return SOCKET_PATH
    _leg_inst, leg_active = _verified_legacy_monitor_ready()
    if leg_active:
        return _LEGACY_SOCKET_PATH
    return SOCKET_PATH


def monitor_status() -> dict[str, Any]:
    installed = MONITOR_PATH.is_file() and UNIT_PATH.is_file()
    active = SOCKET_PATH.exists()
    outdated = installed and installed_monitor_outdated()
    if installed or active:
        return {
            "installed": installed,
            "active": active,
            "outdated": outdated,
            "legacy_service": False,
            "socket_path": str(SOCKET_PATH),
            "label_tr": ("Guardian çekirdek koruması etkin, ancak sürümü güncel değil — yeniden kurarak güncelleyebilirsiniz"
                         if active and outdated else
                         "Guardian çekirdek koruması etkin (anlık dosya erişim kimliği izleniyor)" if active else
                         "Guardian çekirdek koruması kurulu ancak şu an çalışmıyor"),
        }
    leg_installed, leg_active = _verified_legacy_monitor_ready()
    if leg_installed or leg_active:
        return {
            "installed": leg_installed,
            "active": leg_active,
            "outdated": True,
            "legacy_service": True,
            "socket_path": str(_LEGACY_SOCKET_PATH),
            "label_tr": (
                "Guardian çekirdek koruması etkin (eski Jarvis servisi üzerinden anlık erişim kimliği izleniyor — "
                "Yaver servisine yükseltilebilir)"
                if leg_active else
                "Eski Jarvis çekirdek koruması kurulu ancak çalışmıyor (Yaver servisine yükseltin)"
            ),
        }
    return {
        "installed": False,
        "active": False,
        "outdated": False,
        "legacy_service": False,
        "socket_path": str(SOCKET_PATH),
        "label_tr": "Guardian çekirdek koruması kurulu değil (yalnız değişiklik ve açık tutan süreç görülür)",
    }


class AccessEventClient:
    def __init__(self, on_finding: Callable[[dict[str, Any]], None], *, socket_path: Path = SOCKET_PATH,
                 evaluate: Callable[[dict[str, Any]], dict[str, Any] | None] = evaluate_event,
                 state_file: Path | None = None):
        self.on_finding = on_finding
        self.state_file = state_file
        self.last_seen = 0.0
        self._fresh_profile_cutoff = 0.0
        if state_file is not None:
            if state_file.is_file():
                try:
                    self.last_seen = float(state_file.read_text(encoding="utf-8").strip() or 0)
                except (OSError, ValueError):
                    self.last_seen = 0.0
            else:
                # Fresh profile with no prior cursor: ignore stale multi-hour/multi-day real wall-clock
                # events from the shared root monitor ring buffer while keeping a 2-minute startup window
                # (and without breaking synthetic low-epoch timestamps used in unit tests).
                self._fresh_profile_cutoff = max(0.0, time.time() - 120.0)
        self.socket_path = resolve_active_socket_path(socket_path)
        self.evaluate = evaluate
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self.status: dict[str, Any] = {"connected": False, "protocol": "", "targets": 0, "events": 0,
                                       "reported": 0, "limits_tr": ""}

    def start(self) -> None:
        if self._thread is None:
            self._thread = threading.Thread(target=self._run, daemon=True, name="jarvis-guardian-access")
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()

    def handle_line(self, line: str) -> None:
        try:
            ev = json.loads(line)
        except ValueError:
            return
        if ev.get("kind") == "hello":
            self.status.update(protocol=str(ev.get("protocol") or ""), targets=len(ev.get("targets") or []),
                               limits_tr=str(ev.get("limits_tr") or ""))
            return
        t = float(ev.get("time") or 0)
        if self._fresh_profile_cutoff > 0.0 and t >= 1_500_000_000.0 and t < self._fresh_profile_cutoff:
            return  # Stale historical backlog from shared root monitor on a brand-new profile.
        if t and t <= self.last_seen:
            return  # Replayed backlog already handled (reconnect or Yaver restart).
        if t:
            self.last_seen = t
        self.status["events"] += 1
        finding = self.evaluate(ev)
        if finding:
            self.status["reported"] += 1
            self.on_finding(finding)
        # Persist last_seen cursor immediately on alerts or at most once per 300s during benign activity
        # to avoid constant SSD writes on every routine browser/wallet open.
        if t and self.state_file is not None:
            last_saved = float(getattr(self, "_last_state_saved_t", 0.0) or 0.0)
            if finding or (t - last_saved) >= 300.0:
                try:
                    self.state_file.write_text(f"{t}\n", encoding="utf-8")
                    self._last_state_saved_t = t
                except OSError:
                    pass

    def _run(self) -> None:
        backoff = 5.0
        while not self._stop.is_set():
            if not self.socket_path.exists():
                self._stop.wait(60.0)
                continue
            try:
                with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
                    s.connect(str(self.socket_path))
                    self.status["connected"] = True
                    backoff = 5.0
                    buf = b""
                    s.settimeout(5.0)
                    while not self._stop.is_set():
                        try:
                            chunk = s.recv(65536)
                        except socket.timeout:
                            continue
                        if not chunk:
                            break
                        buf += chunk
                        while b"\n" in buf:
                            line, buf = buf.split(b"\n", 1)
                            self.handle_line(line.decode("utf-8", "replace"))
            except OSError:
                pass
            self.status["connected"] = False
            self._stop.wait(backoff)
            backoff = min(backoff * 2, 120.0)
