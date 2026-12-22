"""Closed-schema policy, validation, backup, execution, verification, and rollback
for controlled Linux system administration.

Security invariants:
- ZERO arbitrary shell execution (`shell=False`, fixed `/usr/bin/*` executables only).
- NEVER overwrites vendor/distro base configuration files; ONLY managed `90-yaver-*` drop-ins.
- Hard-blocks path traversal, symlinks, SUID/SGID permission bits, and critical system paths.
- Captures pre-change state + SHA-256 backup before every mutation and verifies post-state.
- Auto-reverts drop-in configuration if primary syntax validation (`udevadm verify`,
  `systemd-analyze verify`, `sysctl`) fails.
- Supports isolated `root_prefix` for deterministic VM/temp-rootfs verification without
  ever touching the host OS during tests.
"""
from __future__ import annotations

import difflib
import grp
import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import shutil
import stat
import subprocess
import time
from typing import Any, Callable


class AdminError(ValueError):
    """Controlled system administration validation or execution failure."""


UNIT_RE = re.compile(r"^[A-Za-z0-9@._-]{1,120}\.(?:service|timer)$")
SLUG_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,48}$")
SYSCTL_KEY_RE = re.compile(r"^[a-z0-9_]+(?:\.[a-z0-9_-]+){1,8}$")
SYSCTL_VAL_RE = re.compile(r"^[A-Za-z0-9_.,:\-\s]{1,160}$")
OWNER_RE = re.compile(r"^[a-z_][a-z0-9_-]{0,31}$")
OP_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{5,64}$")

SERVICE_ACTIONS = frozenset({"start", "stop", "restart", "reload", "enable", "disable"})
POWER_PROFILES = frozenset({"power-saver", "balanced", "performance"})
SYSCTL = shutil.which("sysctl", path="/usr/bin:/usr/sbin") or "/usr/bin/sysctl"  # fixed system folders only
DROPIN_KINDS = frozenset({"sysctl", "udev", "systemd", "modprobe"})

# Critical core/session units always require R3 CRITICAL confirmation.
CRITICAL_UNITS = frozenset({
    "sddm.service",
    "display-manager.service",
    "dbus.service",
    "dbus-broker.service",
    "systemd-logind.service",
    "polkit.service",
    "systemd-udevd.service",
    "systemd-journald.service",
    "NetworkManager.service",
    "systemd-networkd.service",
    "systemd-resolved.service",
    "pipewire.service",
    "wireplumber.service",
    "firewalld.service",
    "ufw.service",
    "nftables.service",
    "iptables.service",
    "ip6tables.service",
    "yaver-muhafiz-erisim.service",
    "sshd.service",
    "ssh.service",
    "apparmor.service",
    "auditd.service",
    "fail2ban.service",
    "emergency.service",
    "rescue.service",
    "systemd-poweroff.service",
    "systemd-reboot.service",
    "systemd-halt.service",
    "systemd-kexec.service",
    "systemd-soft-reboot.service",
})
_BUS_NAMES = ("dbus-",)  # second names of the units above and their like
_NEVER_STARTED = frozenset({"debug-shell.service"})  # a root shell on a text screen, without a password

# Sysctl keys that must NEVER be mutated by automated administration.
BLOCKED_SYSCTL_PREFIXES = (
    "kernel.core_pattern",
    "kernel.modprobe",
    "kernel.hotplug",
    "kernel.kexec_load_disabled",
    "kernel.modules_disabled",
    "kernel.sysrq",
)

_UDEV_TOKEN_RE = re.compile(r'(?P<key>[A-Za-z_]+)(?:\{(?P<attr>[^}]*)\})?\s*(?P<op>==|!=|\+=|-=|:=|=)\s*[ei]?"(?:[^"\\]|\\.)*"')
_UDEV_KEYS = frozenset({
    "ACTION", "DEVPATH", "KERNEL", "KERNELS", "SUBSYSTEM", "SUBSYSTEMS", "DRIVER", "DRIVERS", "ATTR", "ATTRS", "ENV", "TAG", "TAGS",
    "TEST", "CONST", "NAME", "SYMLINK", "OWNER", "GROUP", "MODE", "OPTIONS", "LABEL", "GOTO",
})
# Who may open a device is only decided for devices a person plugs in or uses directly. A rule that hands over a disk or the memory hands
# over the whole computer, and one that hands over a keyboard hands over every
# password typed on it. "hidraw" holds USB keyboards too; opening it was accepted on 22 December and is left as it is.
_UDEV_DEVICES = frozenset({"video4linux", "sound", "backlight", "leds", "i2c-dev", "rfkill", "hidraw"})
_UDEV_ONE_DEVICE = frozenset({"usb", "usb_device", "usbmisc"})  # only with the maker's number: a disk in a USB case is there too
_UDEV_NODES = re.compile(r"(?:hidraw|ttyUSB|ttyACM|video|js|uinput|rfkill|i2c-|kvm)[\w*?\[\]-]*", re.I)
_UDEV_GAMES = frozenset({"ID_INPUT_JOYSTICK", "ID_INPUT_TABLET", "ID_INPUT_ACCELEROMETER"})


def _udev_value(token: str) -> str:
    return token[token.index('"') + 1:-1]


def _opens_only_devices(tokens: list[re.Match[str]]) -> bool:
    asked = {(t.group("key").rstrip("S"), t.group("attr") or ""): _udev_value(t.group(0)) for t in tokens if t.group("op") == "=="}
    maker = bool(re.fullmatch(r"[0-9a-fA-F]{4}", asked.get(("ATTR", "idVendor"), "")))
    game = any(asked.get(("ENV", key)) == "1" for key in _UDEV_GAMES)
    named = False
    for t in tokens:
        key = t.group("key")
        if t.group("op") != "==" or key not in ("SUBSYSTEM", "SUBSYSTEMS", "KERNEL"):
            continue
        for part in _udev_value(t.group(0)).split("|"):
            kind = part.casefold()
            if key == "KERNEL":
                ok = bool(_UDEV_NODES.fullmatch(part)) or part.startswith("event") and game
            elif key == "SUBSYSTEMS":  # any device behind it, a disk in a USB case too: it narrows, it does not name
                ok = kind in _UDEV_DEVICES | _UDEV_ONE_DEVICE | {"input", "tty"}
            else:
                ok = kind in _UDEV_DEVICES or kind in _UDEV_ONE_DEVICE and maker or kind == "input" and game or kind == "tty"
            if not ok:
                return False
            named = named or key == "KERNEL" or key == "SUBSYSTEM" and kind != "tty"  # "tty" alone is every console of the computer
    return named


_PROTECTS_RE = re.compile(r"(?:Private|Protect|Restrict|NoNewPrivileges|LockPersonality)\w*")
_UNIT_LIST_RE = re.compile(r"(?:Wants|WantedBy|After|Before)")


def _check_systemd_value(key: str, value: str) -> None:
    """The name of a setting is not enough: its value can start another unit or take a protection away."""
    value = value.strip()
    if _UNIT_LIST_RE.fullmatch(key):
        for unit in value.split():
            if not re.fullmatch(r"[A-Za-z0-9@._:-]{1,120}\.(?:service|timer|target|socket|path|mount|slice)", unit) or key in ("Wants", "WantedBy") and (
                    unit in _NEVER_STARTED or unit in CRITICAL_UNITS or unit.startswith(_BUS_NAMES)):
                raise AdminError(f"Güvenlik politikası gereği drop-in dosyası '{unit}' birimini çağıramaz.")
    elif _PROTECTS_RE.fullmatch(key) and value.casefold() in ("", "no", "false", "off", "0"):
        raise AdminError(f"Güvenlik politikası gereği drop-in dosyası bir korumayı kapatamaz: {key}={value}")
    elif key == "UMask" and not (re.fullmatch(r"[0-7]{3,4}", value) and int(value, 8) & 0o022 == 0o022):
        raise AdminError("Servisin oluşturduğu dosyalar başkalarının yazmasına açılamaz (UMask en az 0022).")


_GUARD_MODULES_RE = re.compile(r"(?:nf|nft|ip|ip6|x|xt|arp|eb)_?t(?:ables)?\w*|nf_\w+|nft_\w+|ip6?t_\w+|xt_\w+|ip6?table_\w+|apparmor|selinux|lockdown|yama|landlock", re.I)

_SYSTEMD_TUNING_KEY_RE = re.compile(
    r"(?:Memory|CPU|IO|Tasks|Limit|Restart|Timeout|StartLimit|Startup(?:CPU|IO|Memory)|OOM|Nice|Watchdog|Randomized|Accuracy|RuntimeMax|RuntimeRandomized|"
    r"KillMode|KillSignal|ManagedOOM|Slice|Private|Protect|Restrict|NoNewPrivileges|LockPersonality|Log|SyslogIdentifier|UMask|Documentation|"
    r"Description|On(?:Calendar|BootSec|StartupSec|UnitActiveSec|UnitInactiveSec|ActiveSec|ClockChange|TimezoneChange)|Persistent|WakeSystem|"
    r"RemainAfterElapse|FixedRandomDelay|After|Before|Wants|WantedBy|Condition\w+|Type|RemainAfterExit|SuccessExitStatus|SendSIG|Delegate)\w*")

# Critical OS paths permanently forbidden for permission/ownership mutations.
FORBIDDEN_PERM_EXACT = frozenset({
    "/",
    "/bin",
    "/sbin",
    "/lib",
    "/lib64",
    "/usr",
    "/etc",
    "/boot",
    "/efi",
    "/proc",
    "/sys",
    "/dev",
    "/run",
    "/var",
    "/root",
    "/home",
})

FORBIDDEN_PERM_PREFIXES = (
    "/boot/",
    "/efi/",
    "/usr/",
    "/lib/",
    "/lib64/",
    "/bin/",
    "/sbin/",
    "/proc/",
    "/sys/",
    "/dev/",
    "/etc/shadow",
    "/etc/gshadow",
    "/etc/passwd",
    "/etc/group",
    "/etc/sudoers",
    "/etc/polkit-1",
    "/etc/pam.d",
    "/etc/ssh",
    "/etc/ssl",
    "/etc/ca-certificates",
    "/etc/fstab",
    "/etc/crypttab",
    "/etc/default/limine",
    "/etc/default/grub",
    "/etc/systemd/system",
    "/etc/cron",
    "/etc/anacrontab",
    "/etc/systemd",
    "/etc/xdg/autostart",
    "/etc/modprobe.d",
    "/etc/modules-load.d",
    "/etc/sysctl",
    "/etc/tmpfiles.d",
    "/etc/binfmt.d",
    "/etc/NetworkManager/dispatcher.d",
    "/etc/bash",
    "/etc/zsh",
    "/etc/fish",
    "/etc/mkinitcpio",
    "/etc/security",
    "/var/spool/",
    "/root/",
    "/etc/ld.so.preload",
    "/etc/ld.so.conf",
    "/etc/pacman.conf",
    "/etc/pacman.d",
    "/etc/udev/rules.d",
    "/etc/profile",
    "/etc/environment",
    "/var/lib/pacman",
    "/usr/lib/yaver-linux",
    "/var/lib/yaver-linux",
)

# Where files belong to people. Everywhere else a file belongs to the system: it is never handed to a person or opened for writing.
_PERSONAL_PLACES = ("/home/", "/srv/", "/opt/", "/mnt/", "/media/", "/run/media/", "/var/www/", "/tmp/", "/var/tmp/")
_FIRST_PERSON = 1000

SENSITIVE_USER_PARTS = frozenset({
    ".ssh",
    ".gnupg",
    ".aws",
    ".kube",
    ".codex",
    ".gemini",
    ".pki",
    "keyrings",
    "kwalletd",
})


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def admin_plan_digest(plan: dict[str, Any]) -> str:
    canonical = json.dumps(plan, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    return hashlib.sha256(canonical).hexdigest()


def _resolve_under_root(abs_path: str, root_prefix: Path | None) -> Path:
    """Map a validated canonical POSIX absolute path onto `root_prefix` when isolated testing."""
    p = Path(abs_path)
    if not p.is_absolute() or ".." in p.parts:
        raise AdminError("Geçersiz veya göreceli sistem yolu reddedildi.")
    if root_prefix is None or str(root_prefix) == "/":
        return p
    return (root_prefix / abs_path.lstrip("/"))


def _check_no_symlink_components(target: Path, stop_at: Path) -> None:
    """Ensure neither target nor any newly traversed path component below `stop_at` is a symlink."""
    cur = target
    stop = stop_at.resolve()
    while True:
        try:
            if cur.is_symlink():
                raise AdminError(f"Sembolik bağlantı (symlink) güvenlik nedeniyle reddedildi: {cur}")
        except OSError as exc:
            raise AdminError(f"Hedef yol doğrulanamadı: {exc}") from exc
        if cur == stop or cur.parent == cur:
            break
        cur = cur.parent


def _a_persons_group(name: str) -> bool:
    """wheel, users, video: a small number, but people are in it."""
    group = grp.getgrnam(name)
    people = [u for u in pwd.getpwall() if _FIRST_PERSON <= u.pw_uid < 60000]
    return any(u.pw_name in group.gr_mem or u.pw_gid == group.gr_gid for u in people)


def _content_of(fd: int, info: os.stat_result) -> str:
    """What is in the file, so that a file filled anew does not get its old owner back; "" for a folder or a very large file."""
    if not stat.S_ISREG(info.st_mode) or info.st_size > 512 * 1024 * 1024:
        return ""
    digest, at = hashlib.sha256(), 0
    while chunk := os.pread(fd, 1024 * 1024, at):
        digest.update(chunk)
        at += len(chunk)
    return digest.hexdigest()


def _open_beneath(abs_path: str, root_prefix: Path | None) -> int:
    """Open the file folder by folder without following a link anywhere, so a folder swapped after the check leads nowhere else."""
    flags = os.O_NOFOLLOW | os.O_CLOEXEC
    fd = os.open(root_prefix or "/", os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
    try:
        parts = Path(abs_path).parts[1:]
        for i, part in enumerate(parts):
            last = i == len(parts) - 1
            deeper = os.open(part, flags | (os.O_RDONLY | os.O_NONBLOCK if last else os.O_PATH | os.O_DIRECTORY), dir_fd=fd)
            os.close(fd)
            fd = deeper
        info = os.fstat(fd)
        if not (stat.S_ISREG(info.st_mode) or stat.S_ISDIR(info.st_mode)):
            raise AdminError(f"Yalnız dosya ve klasörlerin izni değiştirilebilir: {abs_path}")
        if stat.S_ISREG(info.st_mode) and info.st_nlink > 1:
            raise AdminError(f"Dosyanın başka adları da var (sabit bağlantı); izni değiştirilmedi: {abs_path}")
        return fd
    except FileNotFoundError:
        os.close(fd)
        raise AdminError(f"Hedef yol bulunamadı: {abs_path}") from None
    except OSError as exc:
        os.close(fd)
        raise AdminError(f"Hedef güvenle açılamadı (bağlantı veya erişim): {abs_path}: {exc.strerror}") from exc
    except AdminError:
        os.close(fd)
        raise


def _check_own_records(*paths: Path) -> None:
    """As root, a record is only believed if nobody else could have written it."""
    if os.geteuid() != 0:
        return
    for path in paths:
        info = path.lstat()
        if stat.S_ISLNK(info.st_mode) or info.st_uid != 0 or info.st_mode & 0o022:
            raise AdminError("Yedek kaydı güvenilir değil; işlem yapılmadı.")


def _sysctl_now(keys: list[str], root_prefix: Path | None) -> dict[str, str]:
    now = {}
    for key in keys:
        try:
            now[key] = _resolve_under_root("/proc/sys/" + key.replace(".", "/"), root_prefix).read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            pass
    return now


def _sysctl_back(before: dict[str, str], runner: Callable[..., Any]) -> bool:
    """Give the running kernel its earlier values again; False if one did not come back."""
    done, sysctl = True, shutil.which("sysctl", path="/usr/bin:/usr/sbin") or "/usr/bin/sysctl"
    for key, value in before.items():
        try:
            line = f"{validate_sysctl_key(key)}={validate_sysctl_value(value)}"
        except AdminError:
            done = False
            continue
        done = runner([sysctl, "-w", line], capture_output=True, text=True, timeout=10, check=False).returncode == 0 and done
    return done


def validate_unit_name(unit: str) -> str:
    clean = str(unit or "").strip()
    if not UNIT_RE.fullmatch(clean) or clean.startswith("-"):
        raise AdminError("Geçersiz systemd birim adı (yalnızca *.service veya *.timer kabul edilir).")
    return clean


def is_critical_unit(unit: str) -> bool:
    clean = validate_unit_name(unit)
    return clean in CRITICAL_UNITS or clean in _NEVER_STARTED or clean.startswith(_BUS_NAMES)


def validate_service_action(action: str) -> str:
    clean = str(action or "").strip().lower()
    if clean not in SERVICE_ACTIONS:
        raise AdminError(f"Desteklenmeyen servis eylemi: {action}")
    return clean


def validate_sysctl_key(key: str) -> str:
    clean = str(key or "").strip().replace("/", ".")
    if not SYSCTL_KEY_RE.fullmatch(clean):
        raise AdminError(f"Geçersiz sysctl parametresi: {key}")
    if any(clean == pref or clean.startswith(pref + ".") for pref in BLOCKED_SYSCTL_PREFIXES):
        raise AdminError(f"Güvenlik politikası gereği '{clean}' çekirdek parametresi değiştirilemez.")
    return clean


def validate_sysctl_value(value: str) -> str:
    clean = str(value if value is not None else "").strip()
    if not clean or "\n" in clean or "\r" in clean or not SYSCTL_VAL_RE.fullmatch(clean):
        raise AdminError("Geçersiz sysctl değeri (kontrol karakteri veya desteklenmeyen ifade içeriyor).")
    return clean


def validate_dropin_target(kind: str, name: str, unit: str = "") -> tuple[str, str]:
    """Return `(canonical_system_path, normalized_kind)` for a managed `90-yaver-*` drop-in."""
    k = str(kind or "").strip().lower()
    if k not in DROPIN_KINDS:
        raise AdminError(f"Desteklenmeyen drop-in türü: {kind}")
    if k == "systemd":
        u = validate_unit_name(unit or name)
        slug = str(name or "override").strip().lower()
        if slug == u.lower() or not slug:
            slug = "override"
        if not SLUG_RE.fullmatch(slug):
            raise AdminError("Drop-in adı yalnızca küçük harf, rakam, tire ve alt çizgi içerebilir.")
        fname = "90-yaver.conf" if slug == "override" else f"90-yaver-{slug}.conf"
        return f"/etc/systemd/system/{u}.d/{fname}", k
    slug = str(name or "").strip().lower()
    for ext in (".conf", ".rules"):
        if slug.endswith(ext):
            slug = slug[: -len(ext)]
    if slug.startswith("90-yaver-"):
        slug = slug[len("90-yaver-") :]
    if not SLUG_RE.fullmatch(slug):
        raise AdminError("Drop-in dosya adı geçersiz (yalnızca küçük harf, rakam, tire ve alt çizgi).")
    if k == "sysctl":
        return f"/etc/sysctl.d/90-yaver-{slug}.conf", k
    if k == "udev":
        return f"/etc/udev/rules.d/90-yaver-{slug}.rules", k
    return f"/etc/modprobe.d/90-yaver-{slug}.conf", k


def validate_dropin_content(kind: str, content: str) -> str:
    """Strict syntax and safety validation for managed drop-in files."""
    raw = str(content or "")
    if not raw.strip():
        raise AdminError("Drop-in yapılandırma içeriği boş olamaz.")
    if len(raw.encode("utf-8")) > 32_768:
        raise AdminError("Drop-in yapılandırma içeriği 32 KiB sınırını aşıyor.")
    if "\x00" in raw:
        raise AdminError("Drop-in içeriğinde geçersiz null bayt bulundu.")
    lines = raw.splitlines()
    if kind == "sysctl":
        assignments = 0
        for ln in lines:
            s = ln.strip()
            if not s or s.startswith("#") or s.startswith(";"):
                continue
            if "=" not in s:
                raise AdminError(f"Geçersiz sysctl satırı: {s[:80]}")
            k_part, v_part = s.split("=", 1)
            key = k_part.strip().lstrip("-")
            validate_sysctl_key(key)
            validate_sysctl_value(v_part.strip())
            assignments += 1
        if assignments == 0:
            raise AdminError("sysctl drop-in dosyası en az bir geçerli anahtar=değer satırı içermelidir.")
    elif kind == "udev":
        rules = 0
        # Joined first, a comment ending in "\\" would hide the next line, which udev itself may still read as a rule.
        if any(ln.strip().startswith("#") and ln.rstrip().endswith("\\") for ln in lines):
            raise AdminError("udev drop-in dosyasında yorum satırı '\\' ile bitemez.")
        for ln in re.sub(r"\\[ \t]*\n[ \t]*", "", "\n".join(lines)).split("\n"):
            s = ln.strip()
            if not s or s.startswith("#"):
                continue
            # Read as key, operator, value: a search for "RUN=" missed RUN:= and a name split over two lines.
            tokens = list(_UDEV_TOKEN_RE.finditer(s))
            if any(t.group("key") in ("RUN", "PROGRAM", "IMPORT") for t in tokens) or re.search(r"\b(?:RUN|PROGRAM|IMPORT)\b\s*[{:!+=-]", s):
                raise AdminError("Güvenlik politikası gereği udev drop-in kurallarında RUN/PROGRAM/IMPORT komut çalıştırma yasaktır.")
            if not tokens or _UDEV_TOKEN_RE.sub("", s).strip(" ,\t"):
                raise AdminError(f"Geçersiz udev kural satırı: {s[:80]}")
            for t in tokens:
                key, attr = t.group("key"), t.group("attr") or ""
                if key not in _UDEV_KEYS or (key == "ENV" and t.group("op") not in ("==", "!=") and attr.startswith("SYSTEMD")):
                    raise AdminError(f"udev kuralında izin verilmeyen anahtar: {key}{'{' + attr + '}' if attr else ''}")
                if key == "MODE" and t.group("op") not in ("==", "!="):
                    mode = re.fullmatch(r'[ei]?"([0-7]{3,4})"', t.group(0).split("=", 1)[1].strip())
                    if mode is None or int(mode.group(1), 8) & 0o2:
                        raise AdminError("udev kuralı bir aygıtı bütün kullanıcıların yazmasına açamaz; uaccess etiketi veya grup kullan.")
            opens = any(t.group("op") not in ("==", "!=") and (t.group("key") in ("OWNER", "GROUP", "MODE") or
                        t.group("key") == "TAG" and _udev_value(t.group(0)) in ("uaccess", "seat", "master-of-seat")) for t in tokens)
            if any("\\" in t.group(0) and t.group("op") not in ("==", "!=") for t in tokens):
                raise AdminError("udev kuralında kaçış karakteriyle yazılmış değer kabul edilmez.")
            if opens and not _opens_only_devices(tokens):
                raise AdminError("udev kuralı erişimi yalnız adı belli bir aygıta açabilir: usb için üretici numarası (idVendor), oyun kolu için ID_INPUT_JOYSTICK, seri port için ttyUSB/ttyACM yaz; disk, bellek, klavye ve konsol açılamaz.")
            rules += 1
        if rules == 0:
            raise AdminError("udev drop-in dosyası en az bir geçerli kural satırı içermelidir.")
    elif kind == "systemd":
        has_section = False
        for ln in lines:
            s = ln.strip()
            if not s or s.startswith("#") or s.startswith(";"):
                continue
            if s.startswith("[") and s.endswith("]"):
                sec = s[1:-1].strip()
                if sec not in ("Unit", "Service", "Timer", "Install"):
                    raise AdminError(f"Desteklenmeyen systemd bölümü: [{sec}]")
                has_section = True
                continue
            if "=" not in s:
                raise AdminError(f"Geçersiz systemd drop-in satırı: {s[:80]}")
            k_part = s.split("=", 1)[0].strip()
            if not _SYSTEMD_TUNING_KEY_RE.fullmatch(k_part) or k_part.endswith("Action"):  # StartLimitAction= can switch the computer off
                raise AdminError(
                    f"Güvenlik politikası gereği systemd drop-in dosyasında '{k_part}' ayarlanamaz; yalnız kaynak, zamanlama, yeniden başlatma ve açıklama ayarları değiştirilebilir (komut, ortam, kullanıcı ve klasör bağlama yasaktır)."
                )
            _check_systemd_value(k_part, s.split("=", 1)[1])
        if not has_section:
            raise AdminError("systemd drop-in dosyası en az bir [Service]/[Unit]/[Timer] bölümü içermelidir.")
    elif kind == "modprobe":
        entries = 0
        for ln in lines:
            s = ln.strip()
            if not s or s.startswith("#"):
                continue
            parts = s.split()
            if not parts or parts[0] not in ("options", "blacklist", "softdep"):
                raise AdminError("modprobe drop-in dosyası yalnızca 'options', 'blacklist' veya 'softdep' içerebilir (install/remove yasaktır).")
            if len(parts) < 2 or not re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", parts[1]):
                raise AdminError(f"Geçersiz çekirdek modülü adı: {s[:80]}")
            if _GUARD_MODULES_RE.fullmatch(parts[1].replace("-", "_")) and parts[0] != "softdep":
                raise AdminError(f"Güvenlik politikası gereği koruma modülü ('{parts[1]}') kapatılamaz veya ayarlanamaz.")
            entries += 1
        if entries == 0:
            raise AdminError("modprobe drop-in dosyası en az bir geçerli kayıt içermelidir.")
    return raw.rstrip("\n") + "\n"


def validate_permission_target(
    path_str: str,
    *,
    mode_octal: str = "",
    owner: str = "",
    group: str = "",
) -> dict[str, Any]:
    """Validate narrow permission/ownership changes with hard system-path and SUID/SGID blocks."""
    raw = str(path_str or "").strip()
    if not raw or "\x00" in raw:
        raise AdminError("Hedef yol boş veya geçersiz.")
    p = Path(raw)
    if not p.is_absolute() or ".." in p.parts:
        raise AdminError("İzin değişikliği için mutlak ve geçişsiz (..) dosya yolu gereklidir.")
    norm = "/" + os.path.normpath(raw).lstrip("/")  # "//etc/shadow" is the same file and matched no rule below
    if norm in FORBIDDEN_PERM_EXACT or any(norm == pref or norm.startswith(pref) for pref in FORBIDDEN_PERM_PREFIXES):
        raise AdminError(f"Güvenlik politikası gereği '{norm}' yolu üzerinde izin/sahiplik değişikliği engellendi.")
    if any(part in SENSITIVE_USER_PARTS for part in Path(norm).parts):
        raise AdminError(f"Gizlilik koruması gereği hassas kimlik dizininde ('{norm}') izin değişikliği engellendi.")

    personal = norm.startswith(_PERSONAL_PLACES)
    if norm.startswith("/run/") and not personal:
        raise AdminError(f"Güvenlik politikası gereği '{norm}' yolu üzerinde izin/sahiplik değişikliği engellendi.")

    mode_int: int | None = None
    if mode_octal:
        m = str(mode_octal).strip()
        if m.startswith("0o"):
            m = m[2:]
        if not re.fullmatch(r"[0-7]{3,4}", m):
            raise AdminError(f"Geçersiz sekizlik (octal) izin biçimi: {mode_octal}")
        mode_int = int(m, 8)
        if mode_int & 0o6000:
            raise AdminError("Güvenlik politikası gereği SUID/SGID (4xxx/2xxx) izin bitleri yasaktır.")

    owner_clean = str(owner or "").strip()
    group_clean = str(group or "").strip()
    if owner_clean and not OWNER_RE.fullmatch(owner_clean):
        raise AdminError(f"Geçersiz kullanıcı adı: {owner_clean}")
    if group_clean and not OWNER_RE.fullmatch(group_clean):
        raise AdminError(f"Geçersiz grup adı: {group_clean}")
    if not personal:
        if mode_int is not None and mode_int & 0o022:
            raise AdminError(f"Sistem dosyası ('{norm}') grup veya herkes için yazılabilir yapılamaz.")
        def group_number(name: str) -> int:
            return grp.getgrnam(name).gr_gid
        for name, find in ((owner_clean, lambda n: pwd.getpwnam(n).pw_uid), (group_clean, group_number)):
            if not name:
                continue
            try:
                number = find(name)
            except KeyError:
                raise AdminError(f"Kullanıcı veya grup bulunamadı: {name}") from None
            if number >= _FIRST_PERSON or number and find is group_number and _a_persons_group(name):
                raise AdminError(f"Sistem dosyası ('{norm}') bir kullanıcıya devredilemez: {name}")
    if mode_int is None and not owner_clean and not group_clean:
        raise AdminError("En az bir izin modu (mode_octal), sahip (owner) veya grup (group) belirtilmelidir.")

    return {
        "path": norm,
        "mode_int": mode_int,
        "mode_octal": f"{mode_int:04o}" if mode_int is not None else "",
        "owner": owner_clean,
        "group": group_clean,
    }


def make_unified_diff(old_text: str, new_text: str, path_label: str) -> str:
    diff = list(
        difflib.unified_diff(
            old_text.splitlines(keepends=True),
            new_text.splitlines(keepends=True),
            fromfile=f"a{path_label}",
            tofile=f"b{path_label}",
            n=3,
        )
    )
    return "".join(diff) if diff else "(içerik değişikliği yok)"


def _backup_root(root_prefix: Path | None) -> Path:
    base = _resolve_under_root("/var/lib/yaver-linux/backups", root_prefix)
    return base


def _atomic_write_text(target: Path, content: str, *, mode: int = 0o644) -> None:
    target.parent.mkdir(parents=True, exist_ok=True, mode=0o755)
    tmp = target.parent / f".{target.name}.yaver-tmp-{os.getpid()}-{time.monotonic_ns()}"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, mode)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(content)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, mode)
        os.replace(tmp, target)
    except Exception:
        try:
            tmp.unlink(missing_ok=True)
        except OSError:
            pass
        raise


def verify_dropin_syntax(
    kind: str,
    target_path: Path,
    *,
    runner: Callable[..., Any] = subprocess.run,
    root_prefix: Path | None = None,
) -> tuple[bool, str]:
    """Run primary system syntax validators on a drop-in before committing it."""
    if kind == "udev":
        udevadm = Path("/usr/bin/udevadm")
        if udevadm.is_file():
            proc = runner(
                [str(udevadm), "verify", str(target_path)],
                capture_output=True,
                text=True,
                timeout=10,
                check=False,
            )
            if proc.returncode != 0:
                detail = (proc.stderr or proc.stdout or "").strip()[:300]
                return False, f"udevadm verify başarısız: {detail or 'sözdizimi hatası'}"
            return True, "udevadm verify geçti"
        return True, "udevadm bulunamadı; şema doğrulaması geçti"

    if kind == "sysctl":
        # On live root (no root_prefix), verify keys exist in /proc/sys and optionally run sysctl --load
        if root_prefix is None or str(root_prefix) == "/":
            for ln in target_path.read_text(encoding="utf-8", errors="replace").splitlines():
                s = ln.strip()
                if not s or s.startswith(("#", ";")):
                    continue
                k = s.split("=", 1)[0].strip().lstrip("-")
                proc_node = Path("/proc/sys") / k.replace(".", "/")
                if not proc_node.exists():
                    return False, f"Çekirdek parametresi sistemde bulunamadı: {k}"
        return True, "sysctl parametre doğrulaması geçti"

    if kind == "systemd":
        if root_prefix is None or str(root_prefix) == "/":
            sa = Path("/usr/bin/systemd-analyze")
            if sa.is_file():
                # Derive unit name from <unit>.d parent
                unit_name = target_path.parent.name[:-2] if target_path.parent.name.endswith(".d") else ""
                if unit_name and UNIT_RE.fullmatch(unit_name):
                    proc = runner(
                        [str(sa), "verify", unit_name],
                        capture_output=True,
                        text=True,
                        timeout=10,
                        check=False,
                    )
                    # systemd-analyze verify may exit non-zero for unrelated warnings; flag fatal errors on our drop-in
                    combined = (proc.stderr or "") + "\n" + (proc.stdout or "")
                    if proc.returncode != 0 and str(target_path) in combined:
                        return False, f"systemd-analyze verify hatası: {combined.strip()[:300]}"
        return True, "systemd drop-in doğrulaması geçti"

    return True, "modprobe şema doğrulaması geçti"


def apply_admin_operation(
    operation: dict[str, Any],
    *,
    root_prefix: Path | None = None,
    runner: Callable[..., Any] = subprocess.run,
    backup_base: Path | None = None,
) -> dict[str, Any]:
    """Execute one closed-schema administration operation with backup, verification, and rollback manifest."""
    if not isinstance(operation, dict):
        raise AdminError("Geçersiz yönetim işlem şeması.")
    op_type = str(operation.get("op") or "").strip().lower()
    op_id = str(operation.get("op_id") or "").strip()
    if not OP_ID_RE.fullmatch(op_id):
        raise AdminError("Geçersiz işlem kimliği (op_id).")

    bbase = backup_base or _backup_root(root_prefix)
    bbase.mkdir(parents=True, exist_ok=True, mode=0o700)
    if root_prefix is None or str(root_prefix) == "/":
        _check_own_records(bbase)
    op_dir = bbase / op_id
    if os.path.lexists(op_dir):
        raise AdminError("Bu işlem kimliği daha önce kullanıldı; eski yedeğin üzerine yazılmaz.")

    if op_type == "apply_dropin":
        kind = str(operation.get("kind") or "").strip().lower()
        name = str(operation.get("name") or "").strip()
        unit = str(operation.get("unit") or "").strip()
        canonical_path, norm_kind = validate_dropin_target(kind, name, unit=unit)
        new_content = validate_dropin_content(norm_kind, str(operation.get("content") or ""))
        target = _resolve_under_root(canonical_path, root_prefix)
        stop_root = root_prefix if root_prefix is not None else Path("/")
        _check_no_symlink_components(target, stop_root)

        existed = target.exists()
        old_bytes = target.read_bytes() if existed else b""
        old_sha = sha256_bytes(old_bytes) if existed else ""
        old_mode = stat.S_IMODE(target.lstat().st_mode) if existed else 0o644

        op_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        if existed:
            (op_dir / "original.bak").write_bytes(old_bytes)
        manifest = {
            "op_id": op_id,
            "op": "apply_dropin",
            "kind": norm_kind,
            "path": canonical_path,
            "existed": existed,
            "old_sha256": old_sha,
            "old_mode": old_mode,
            "new_sha256": sha256_bytes(new_content.encode("utf-8")),
            "running": _sysctl_now([ln.split("=", 1)[0].strip().lstrip("-").replace("/", ".") for ln in new_content.splitlines()
                                    if "=" in ln and not ln.strip().startswith(("#", ";"))], root_prefix) if norm_kind == "sysctl" else {},
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        }
        (op_dir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

        _atomic_write_text(target, new_content, mode=0o644)

        ok_verify, verify_note = verify_dropin_syntax(norm_kind, target, runner=runner, root_prefix=root_prefix)
        if not ok_verify:
            # Auto-revert immediately on syntax failure!
            if existed:
                _atomic_write_text(target, old_bytes.decode("utf-8", errors="replace"), mode=old_mode)
            else:
                target.unlink(missing_ok=True)
            raise AdminError(f"Doğrulama başarısız olduğu için değişiklik otomatik geri alındı: {verify_note}")

        reload_note = ""
        is_live_root = root_prefix is None or str(root_prefix) == "/"
        if is_live_root and operation.get("reload", True):
            if norm_kind == "sysctl":
                p = runner([SYSCTL, "--load", str(target)], capture_output=True, text=True, timeout=10, check=False)
                if p.returncode != 0:
                    if existed:
                        _atomic_write_text(target, old_bytes.decode("utf-8", errors="replace"), mode=old_mode)
                    else:
                        target.unlink(missing_ok=True)
                    back = "değişiklik geri alındı" if _sysctl_back(manifest["running"], runner) else "dosya geri alındı, çalışan değerlerin bir kısmı geri alınamadı"
                    raise AdminError(f"sysctl --load başarısız, {back}: {(p.stderr or p.stdout).strip()[:220]}")
                reload_note = "sysctl --load uygulandı"
            elif norm_kind == "udev":
                p = runner(["/usr/bin/udevadm", "control", "--reload-rules"], capture_output=True, text=True, timeout=10, check=False)
                reload_note = "udev kuralları yenilendi" if p.returncode == 0 else "udev kuralları yazıldı (yenileme uyarısı)"
            elif norm_kind == "systemd":
                p = runner(["/usr/bin/systemctl", "daemon-reload"], capture_output=True, text=True, timeout=10, check=False)
                reload_note = "systemd daemon-reload uygulandı" if p.returncode == 0 else "daemon-reload uyarısı"

        final_sha = sha256_bytes(target.read_bytes())
        return {
            "ok": True,
            "verified": final_sha == manifest["new_sha256"],
            "op_id": op_id,
            "op": "apply_dropin",
            "kind": norm_kind,
            "path": canonical_path,
            "existed": existed,
            "old_sha256": old_sha,
            "new_sha256": final_sha,
            "backup_dir": str(op_dir),
            "verify_note": verify_note,
            "reload_note": reload_note,
            "rollback_available": True,
        }

    if op_type == "set_sysctl":
        key = validate_sysctl_key(str(operation.get("key") or ""))
        value = validate_sysctl_value(str(operation.get("value") or ""))
        persist_slug = str(operation.get("persist_slug") or "").strip()
        is_live_root = root_prefix is None or str(root_prefix) == "/"
        proc_node = _resolve_under_root("/proc/sys/" + key.replace(".", "/"), root_prefix)
        if not proc_node.exists():
            raise AdminError(f"Çekirdek parametresi bulunamadı: {key}")
        old_val = proc_node.read_text(encoding="utf-8", errors="replace").strip()

        op_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        dropin_path = ""
        dropin_existed = False
        dropin_old_bytes = b""
        if persist_slug:
            dropin_path, _ = validate_dropin_target("sysctl", persist_slug)
            dt = _resolve_under_root(dropin_path, root_prefix)
            _check_no_symlink_components(dt, root_prefix or Path("/"))
            if dt.exists():
                dropin_existed = True
                dropin_old_bytes = dt.read_bytes()
                (op_dir / "dropin.bak").write_bytes(dropin_old_bytes)

        manifest = {
            "op_id": op_id,
            "op": "set_sysctl",
            "key": key,
            "old_value": old_val,
            "new_value": value,
            "dropin_path": dropin_path,
            "dropin_existed": dropin_existed,
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        }
        (op_dir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

        if is_live_root:
            p = runner([SYSCTL, "-w", f"{key}={value}"], capture_output=True, text=True, timeout=10, check=False)
            if p.returncode != 0:
                raise AdminError(f"sysctl uygulanamadı: {(p.stderr or p.stdout).strip()[:240]}")
        else:
            proc_node.write_text(value + "\n", encoding="utf-8")

        if dropin_path:
            dt = _resolve_under_root(dropin_path, root_prefix)
            _atomic_write_text(dt, f"# Managed by Yaver Linux ({op_id})\n{key} = {value}\n", mode=0o644)

        observed = proc_node.read_text(encoding="utf-8", errors="replace").strip()
        return {
            "ok": True,
            "verified": observed == value,
            "op_id": op_id,
            "op": "set_sysctl",
            "key": key,
            "old_value": old_val,
            "new_value": value,
            "observed_value": observed,
            "dropin_path": dropin_path,
            "backup_dir": str(op_dir),
            "rollback_available": True,
        }

    if op_type == "manage_service":
        unit = validate_unit_name(str(operation.get("unit") or ""))
        action = validate_service_action(str(operation.get("action") or ""))
        if unit in _NEVER_STARTED and action not in ("stop", "disable"):
            raise AdminError(f"Güvenlik politikası gereği '{unit}' başlatılamaz: parola sormadan yönetici komut satırı açar.")
        scope = str(operation.get("scope") or "system").strip().lower()
        if scope not in ("system", "user"):
            raise AdminError("Geçersiz systemd kapsamı (system veya user olmalıdır).")
        base_cmd = ["/usr/bin/systemctl"] + (["--user"] if scope == "user" else [])

        pre_active = runner([*base_cmd, "is-active", unit], capture_output=True, text=True, timeout=8, check=False).stdout.strip()
        pre_enabled = runner([*base_cmd, "is-enabled", unit], capture_output=True, text=True, timeout=8, check=False).stdout.strip()

        op_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        manifest = {
            "op_id": op_id,
            "op": "manage_service",
            "unit": unit,
            "scope": scope,
            "action": action,
            "pre_active": pre_active,
            "pre_enabled": pre_enabled,
            "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        }
        (op_dir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

        exec_res = runner([*base_cmd, action, unit], capture_output=True, text=True, timeout=20, check=False)
        if exec_res.returncode != 0:
            detail = (exec_res.stderr or exec_res.stdout or "").strip()[:300]
            raise AdminError(f"systemctl {action} {unit} başarısız: {detail or 'çıkış kodu ' + str(exec_res.returncode)}")

        post_active = runner([*base_cmd, "is-active", unit], capture_output=True, text=True, timeout=8, check=False).stdout.strip()
        post_enabled = runner([*base_cmd, "is-enabled", unit], capture_output=True, text=True, timeout=8, check=False).stdout.strip()
        verified = True
        if action in ("start", "restart"):
            verified = post_active == "active"
        elif action == "stop":
            verified = post_active != "active"
        elif action == "enable":
            verified = post_enabled == "enabled"
        elif action == "disable":
            verified = post_enabled != "enabled"

        return {
            "ok": True,
            "verified": verified,
            "op_id": op_id,
            "op": "manage_service",
            "unit": unit,
            "scope": scope,
            "action": action,
            "pre_active": pre_active,
            "post_active": post_active,
            "pre_enabled": pre_enabled,
            "post_enabled": post_enabled,
            "backup_dir": str(op_dir),
            "rollback_available": True,
        }

    if op_type == "set_permissions":
        spec = validate_permission_target(
            str(operation.get("path") or ""),
            mode_octal=str(operation.get("mode_octal") or ""),
            owner=str(operation.get("owner") or ""),
            group=str(operation.get("group") or ""),
        )
        target = _resolve_under_root(spec["path"], root_prefix)
        _check_no_symlink_components(target, root_prefix or Path("/"))
        perm_fd = _open_beneath(spec["path"], root_prefix)
        try:
            st = os.fstat(perm_fd)
            old_mode, old_uid, old_gid = stat.S_IMODE(st.st_mode), st.st_uid, st.st_gid
            new_mode = old_mode if spec["mode_int"] is None else spec["mode_int"]
            if stat.S_ISREG(st.st_mode) and old_mode & 0o6000:
                raise AdminError(f"'{spec['path']}' sahibinin yetkisiyle çalışan bir program (SUID/SGID); izni ve sahibi değiştirilmez.")
            if not spec["path"].startswith(_PERSONAL_PLACES):
                if new_mode & 0o004 and not old_mode & 0o004:
                    raise AdminError(f"Gizli sistem dosyası ('{spec['path']}') herkesin okumasına açılamaz.")
                if new_mode & 0o020 and spec["group"] not in ("", "root"):
                    raise AdminError(f"Grubun yazabildiği sistem dosyası ('{spec['path']}') başka gruba verilemez.")
            op_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
            manifest = {
                "op_id": op_id,
                "op": "set_permissions",
                "path": spec["path"],
                "file": [st.st_dev, st.st_ino],
                "content": _content_of(perm_fd, st),
                "old_mode": old_mode,
                "old_uid": old_uid,
                "old_gid": old_gid,
                "new_mode": spec["mode_int"],
                "owner": spec["owner"],
                "group": spec["group"],
                "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
            }
            (op_dir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
            if spec["owner"] or spec["group"]:
                uid = pwd.getpwnam(spec["owner"]).pw_uid if spec["owner"] else -1
                gid = grp.getgrnam(spec["group"]).gr_gid if spec["group"] else -1
                os.fchown(perm_fd, uid, gid)
            if spec["mode_int"] is not None:
                os.fchmod(perm_fd, spec["mode_int"])
            after = os.fstat(perm_fd)
        finally:
            os.close(perm_fd)
        after_mode = stat.S_IMODE(after.st_mode)
        verified = (spec["mode_int"] is None or after_mode == spec["mode_int"])
        return {
            "ok": True,
            "verified": verified,
            "op_id": op_id,
            "op": "set_permissions",
            "path": spec["path"],
            "old_mode": f"{old_mode:04o}",
            "new_mode": f"{after_mode:04o}",
            "old_uid": old_uid,
            "old_gid": old_gid,
            "new_uid": after.st_uid,
            "new_gid": after.st_gid,
            "backup_dir": str(op_dir),
            "rollback_available": True,
        }

    if op_type == "rollback":
        target_op_id = str(operation.get("target_op_id") or "").strip()
        if not OP_ID_RE.fullmatch(target_op_id):
            raise AdminError("Geçersiz geri alma işlem kimliği.")
        src_dir = bbase / target_op_id
        manifest_file = src_dir / "manifest.json"
        if not manifest_file.is_file():
            raise AdminError(f"'{target_op_id}' için yedek/geri alma kaydı bulunamadı.")
        if root_prefix is None or str(root_prefix) == "/":
            _check_own_records(src_dir, *src_dir.iterdir())
        manifest = json.loads(manifest_file.read_text(encoding="utf-8"))
        orig_op = manifest.get("op")

        if orig_op == "apply_dropin":
            target = _resolve_under_root(manifest["path"], root_prefix)
            _check_no_symlink_components(target, root_prefix or Path("/"))
            if manifest.get("existed"):
                bak = src_dir / "original.bak"
                if not bak.is_file():
                    raise AdminError("Yedek dosya bulunamadı; geri alma yapılamadı.")
                bak_bytes = bak.read_bytes()
                if sha256_bytes(bak_bytes) != manifest.get("old_sha256"):
                    raise AdminError("Yedek dosyanın SHA-256 doğrulaması başarısız; geri alma durduruldu.")
                _atomic_write_text(target, bak_bytes.decode("utf-8", errors="replace"), mode=int(manifest.get("old_mode", 0o644)))
                verified = sha256_bytes(target.read_bytes()) == manifest["old_sha256"]
            else:
                target.unlink(missing_ok=True)
                verified = not target.exists()
            is_live_root = root_prefix is None or str(root_prefix) == "/"
            if is_live_root:
                if manifest.get("kind") == "udev":
                    runner(["/usr/bin/udevadm", "control", "--reload-rules"], capture_output=True, text=True, timeout=10, check=False)
                elif manifest.get("kind") == "systemd":
                    runner(["/usr/bin/systemctl", "daemon-reload"], capture_output=True, text=True, timeout=10, check=False)
                elif manifest.get("kind") == "sysctl":
                    verified = _sysctl_back(manifest.get("running") or {}, runner) and verified and "running" in manifest
            return {
                "ok": True,
                "verified": verified,
                "op_id": op_id,
                "rolled_back_op_id": target_op_id,
                "orig_op": orig_op,
                "path": manifest["path"],
                "restored_previous_file": bool(manifest.get("existed")),
            }

        if orig_op == "set_sysctl":
            key = validate_sysctl_key(manifest["key"])
            old_val = validate_sysctl_value(manifest["old_value"])
            proc_node = _resolve_under_root("/proc/sys/" + key.replace(".", "/"), root_prefix)
            is_live_root = root_prefix is None or str(root_prefix) == "/"
            if is_live_root:
                p = runner([SYSCTL, "-w", f"{key}={old_val}"], capture_output=True, text=True, timeout=10, check=False)
                if p.returncode != 0:
                    raise AdminError(f"sysctl geri alınamadı: {(p.stderr or p.stdout).strip()[:200]}")
            else:
                proc_node.write_text(old_val + "\n", encoding="utf-8")
            if manifest.get("dropin_path"):
                dt = _resolve_under_root(manifest["dropin_path"], root_prefix)
                if manifest.get("dropin_existed") and (src_dir / "dropin.bak").is_file():
                    _atomic_write_text(dt, (src_dir / "dropin.bak").read_text(encoding="utf-8"), mode=0o644)
                else:
                    dt.unlink(missing_ok=True)
            observed = proc_node.read_text(encoding="utf-8", errors="replace").strip()
            return {
                "ok": True,
                "verified": observed == old_val,
                "op_id": op_id,
                "rolled_back_op_id": target_op_id,
                "orig_op": orig_op,
                "key": key,
                "restored_value": observed,
            }

        if orig_op == "set_permissions":
            target = _resolve_under_root(manifest["path"], root_prefix)
            _check_no_symlink_components(target, root_prefix or Path("/"))
            rb_fd = _open_beneath(manifest["path"], root_prefix)
            try:
                now, old_mode = os.fstat(rb_fd), int(manifest["old_mode"])
                same = manifest.get("file") == [now.st_dev, now.st_ino] and manifest.get("content") == _content_of(rb_fd, now)
                if not same or stat.S_ISREG(now.st_mode):
                    old_mode &= 0o1777  # nothing gets the right to run as its owner from a record
                if not same and stat.S_ISREG(now.st_mode) and int(manifest["old_uid"]) != now.st_uid:
                    raise AdminError(f"'{manifest['path']}' o günden beri değişmiş; eski sahibine geri verilmedi. İçeriğini denetleyip sahibini ayrıca değiştirin.")
                if os.geteuid() == 0:
                    os.fchown(rb_fd, int(manifest["old_uid"]), int(manifest["old_gid"]))
                os.fchmod(rb_fd, old_mode)
                after = os.fstat(rb_fd)
            finally:
                os.close(rb_fd)
            return {
                "ok": True,
                "verified": stat.S_IMODE(after.st_mode) == int(manifest["old_mode"]),
                "op_id": op_id,
                "rolled_back_op_id": target_op_id,
                "orig_op": orig_op,
                "path": manifest["path"],
                "restored_mode": f"{stat.S_IMODE(after.st_mode):04o}",
            }

        if orig_op == "manage_service":
            unit = validate_unit_name(manifest["unit"])
            scope = manifest.get("scope", "system")
            base_cmd = ["/usr/bin/systemctl"] + (["--user"] if scope == "user" else [])
            rev_action = ""
            if manifest["action"] in ("start", "restart") and manifest.get("pre_active") != "active":
                rev_action = "stop"
            elif manifest["action"] == "stop" and manifest.get("pre_active") == "active":
                rev_action = "start"
            elif manifest["action"] == "enable" and manifest.get("pre_enabled") != "enabled":
                rev_action = "disable"
            elif manifest["action"] == "disable" and manifest.get("pre_enabled") == "enabled":
                rev_action = "enable"
            if rev_action:
                res = runner([*base_cmd, rev_action, unit], capture_output=True, text=True, timeout=20, check=False)
                if res.returncode != 0:
                    raise AdminError(f"Servis geri alma başarısız ({rev_action} {unit}).")
            post_active = runner([*base_cmd, "is-active", unit], capture_output=True, text=True, timeout=8, check=False).stdout.strip()
            post_enabled = runner([*base_cmd, "is-enabled", unit], capture_output=True, text=True, timeout=8, check=False).stdout.strip()
            back = {"start": post_active == "active", "stop": post_active != "active",
                    "enable": post_enabled == "enabled", "disable": post_enabled != "enabled"}
            return {
                "ok": True,
                "verified": back.get(rev_action, True),
                "op_id": op_id,
                "rolled_back_op_id": target_op_id,
                "orig_op": orig_op,
                "unit": unit,
                "reverse_action": rev_action or "none_needed",
                "post_active": post_active,
                "post_enabled": post_enabled,
            }

        raise AdminError(f"Desteklenmeyen geri alma türü: {orig_op}")

    if op_type == "clean_pacman_cache":
        keep_raw = operation.get("keep_versions", 2)
        if isinstance(keep_raw, bool) or not isinstance(keep_raw, int) or not (1 <= keep_raw <= 10):
            raise AdminError("Pacman önbellek sürüm koruma sayısı 1 ile 10 arasında tam sayı olmalıdır.")
        paccache_bin = Path("/usr/bin/paccache")
        if not paccache_bin.is_file():
            raise AdminError("`/usr/bin/paccache` bulunamadı (`pacman-contrib` kurulu değil).")
        cache_dir = _resolve_under_root("/var/cache/pacman/pkg", root_prefix)
        _check_no_symlink_components(cache_dir, root_prefix or Path("/"))
        if not cache_dir.is_dir():
            raise AdminError("`/var/cache/pacman/pkg` dizini bulunamadı.")

        def _measure_pkg_cache(directory: Path) -> tuple[int, int]:
            cnt, total = 0, 0
            try:
                for entry in os.scandir(directory):
                    if entry.is_file(follow_symlinks=False):
                        cnt += 1
                        try:
                            total += entry.stat(follow_symlinks=False).st_size
                        except OSError:
                            pass
            except OSError:
                pass
            return cnt, total

        before_files, before_bytes = _measure_pkg_cache(cache_dir)
        argv = [str(paccache_bin), "-r", "-k", str(keep_raw)]
        if root_prefix is not None and str(root_prefix) != "/":
            argv.extend(["-c", str(cache_dir)])
        res = runner(
            argv,
            capture_output=True, text=True, timeout=120, check=False,
            env={"PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8"},
        )
        after_files, after_bytes = _measure_pkg_cache(cache_dir)
        # paccache returns 0 on success or "no candidate packages found"
        if res.returncode != 0 and "no candidate packages" not in ((res.stdout or "") + (res.stderr or "")).lower():
            raise AdminError(f"paccache temizliği başarısız: {(res.stderr or res.stdout).strip()[:200]}")
        reclaimed_bytes = max(0, before_bytes - after_bytes)
        removed_files = max(0, before_files - after_files)
        return {
            "ok": True,
            "verified": True,
            "op_id": op_id,
            "op": "clean_pacman_cache",
            "keep_versions": keep_raw,
            "before_files": before_files,
            "after_files": after_files,
            "removed_files": removed_files,
            "before_bytes": before_bytes,
            "after_bytes": after_bytes,
            "reclaimed_bytes": reclaimed_bytes,
            "rollback_available": False,
        }

    raise AdminError(f"Desteklenmeyen yönetim işlemi: {op_type}")
