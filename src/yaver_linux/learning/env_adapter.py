"""Environment Profile & Dynamic Skill Adaptation Layer (Phase 6.8).

Adapts general Linux skills to the detected distribution, package manager, desktop
environment, display session, audio stack, GPU vendor, and backup tooling WITHOUT
hardcoding user sentences or claiming unverified support on untested distros.

Honesty invariant:
- Only platforms genuinely tested and verified in Yaver acceptance (`cachyos-kde-wayland`,
  plus Arch-compatible KDE Wayland when explicitly matching) carry `verified` status.
- Other distros (Ubuntu/Debian, Fedora, openSUSE, GNOME, X11, etc.) receive dynamic
  method adaptation clearly labeled as `unverified_adapted` ("Bu dağıtımda canlı test
  edilmedi — genel yöntem uyarlaması").
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import os
from pathlib import Path
import shutil
from typing import Any


@dataclass(frozen=True)
class EnvironmentProfile:
    """Read-only snapshot of the current Linux distribution, desktop, hardware, and tooling."""

    distro_id: str
    distro_name: str
    distro_family: str          # arch | debian | fedora | suse | unknown
    desktop_env: str            # kde | gnome | xfce | hyprland | unknown
    display_session: str        # wayland | x11 | unknown
    package_manager: str        # pacman | apt | dnf | zypper | unknown
    gpu_vendor: str             # amd | nvidia | intel | unknown
    audio_stack: str            # pipewire | pulseaudio | alsa | unknown
    has_flatpak: bool
    has_snapper: bool
    has_limine: bool
    has_btrfs: bool
    has_timeshift: bool
    has_steam: bool
    has_gamemode: bool
    has_mangohud: bool
    has_bluetoothctl: bool
    has_nmcli: bool
    has_ufw: bool
    has_firewalld: bool
    platform_key: str           # e.g. "cachyos-kde-wayland"

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @property
    def is_verified_cachyos_kde_wayland(self) -> bool:
        return (
            self.distro_id == "cachyos"
            and self.desktop_env == "kde"
            and self.display_session == "wayland"
        )

    def verification_status(self, verified_platforms: tuple[str, ...] | list[str]) -> tuple[bool, str, str]:
        """Return `(is_verified, tier, badge_tr)` honestly for the active environment."""
        vset = {str(p).strip().lower() for p in (verified_platforms or ()) if str(p).strip()}
        if self.platform_key in vset:
            return True, "verified", "CachyOS / KDE Wayland doğrulandı"
        if "linux-generic" in vset and self.is_verified_cachyos_kde_wayland:
            return True, "verified", "CachyOS / KDE Wayland doğrulandı"
        return (
            False,
            "unverified_adapted",
            f"{self.distro_name} ({self.desktop_label_tr}) — genel uyarlama (canlı test edilmedi)",
        )

    @property
    def desktop_label_tr(self) -> str:
        labels = {
            "kde": "KDE Plasma",
            "gnome": "GNOME",
            "xfce": "XFCE",
            "hyprland": "Hyprland",
        }
        base = labels.get(self.desktop_env, "Linux Masaüstü")
        if self.display_session == "wayland":
            return f"{base} Wayland"
        if self.display_session == "x11":
            return f"{base} X11"
        return base

    @property
    def pkg_manager_label_tr(self) -> str:
        labels = {
            "pacman": "Pacman (resmî Arch/CachyOS depoları)",
            "apt": "APT (Debian/Ubuntu depoları)",
            "dnf": "DNF (Fedora depoları)",
            "zypper": "Zypper (openSUSE depoları)",
        }
        base = labels.get(self.package_manager, "sistem paket yöneticisi")
        if self.has_flatpak:
            return f"{base} + Flatpak"
        return base

    @property
    def gpu_stack_label_tr(self) -> str:
        if self.gpu_vendor == "amd":
            return "AMD Radeon (açık kaynak Mesa / RADV Vulkan)"
        if self.gpu_vendor == "nvidia":
            return "NVIDIA (sürücü ve Vulkan katmanı)"
        if self.gpu_vendor == "intel":
            return "Intel (açık kaynak Mesa / ANV Vulkan)"
        return "ekran kartı sürücüsü ve Vulkan katmanı"

    @property
    def audio_stack_label_tr(self) -> str:
        if self.audio_stack == "pipewire":
            return "PipeWire / WirePlumber"
        if self.audio_stack == "pulseaudio":
            return "PulseAudio"
        return "sistem ses katmanı"

    @property
    def snapshot_tool_label_tr(self) -> str:
        if self.has_snapper and self.has_btrfs:
            if self.has_limine:
                return "Btrfs + Snapper anlık görüntüleri ve Limine önyükleme menüsü"
            return "Btrfs + Snapper anlık görüntüleri"
        if self.has_timeshift:
            return "Timeshift sistem anlık görüntüleri"
        return "sistem anlık görüntüsü ve bağımsız harici yedekleme"

    @property
    def firewall_label_tr(self) -> str:
        if self.has_ufw:
            return "UFW güvenlik duvarı"
        if self.has_firewalld:
            return "firewalld güvenlik duvarı"
        return "sistem güvenlik duvarı ve ağ bağlantı noktaları"


def _parse_os_release(path: Path = Path("/etc/os-release")) -> tuple[str, str, list[str]]:
    distro_id = "unknown"
    pretty_name = "Linux"
    id_like: list[str] = []
    try:
        if path.is_file():
            for raw in path.read_text(encoding="utf-8", errors="ignore").splitlines():
                line = raw.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, _, val = line.partition("=")
                val = val.strip().strip('"').strip("'")
                if key == "ID":
                    distro_id = val.lower()
                elif key == "PRETTY_NAME":
                    pretty_name = val
                elif key == "NAME" and pretty_name == "Linux":
                    pretty_name = val
                elif key == "ID_LIKE":
                    id_like = [x.lower() for x in val.split() if x.strip()]
    except OSError:
        pass
    return distro_id, pretty_name, id_like


def _detect_distro_family(distro_id: str, id_like: list[str], pkg_mgr: str) -> str:
    tokens = {distro_id, *id_like}
    if tokens & {"cachyos", "arch", "endeavouros", "manjaro", "garuda"} or pkg_mgr == "pacman":
        return "arch"
    if tokens & {"ubuntu", "debian", "linuxmint", "pop", "elementary", "zorin"} or pkg_mgr == "apt":
        return "debian"
    if tokens & {"fedora", "rhel", "centos", "nobara", "bazzite"} or pkg_mgr == "dnf":
        return "fedora"
    if tokens & {"opensuse", "opensuse-tumbleweed", "opensuse-leap", "suse"} or pkg_mgr == "zypper":
        return "suse"
    return "unknown"


def _detect_desktop_env(env: dict[str, str]) -> str:
    raw = f"{env.get('XDG_CURRENT_DESKTOP', '')} {env.get('DESKTOP_SESSION', '')}".lower()
    if "kde" in raw or "plasma" in raw:
        return "kde"
    if "gnome" in raw or "ubuntu" in raw:
        return "gnome"
    if "xfce" in raw:
        return "xfce"
    if "hyprland" in raw:
        return "hyprland"
    return "unknown"


def _detect_display_session(env: dict[str, str]) -> str:
    st = str(env.get("XDG_SESSION_TYPE") or "").strip().lower()
    if st in ("wayland", "x11"):
        return st
    if env.get("WAYLAND_DISPLAY"):
        return "wayland"
    if env.get("DISPLAY"):
        return "x11"
    return "unknown"


def _detect_gpu_vendor(drm_root: Path = Path("/sys/class/drm")) -> str:
    try:
        if drm_root.is_dir():
            for card in sorted(drm_root.glob("card[0-9]*/device/vendor")):
                vid = card.read_text(encoding="utf-8", errors="ignore").strip().lower()
                if vid == "0x1002":
                    return "amd"
                if vid == "0x10de":
                    return "nvidia"
                if vid == "0x8086":
                    return "intel"
    except OSError:
        pass
    return "unknown"


def _detect_btrfs(mounts_path: Path = Path("/proc/mounts")) -> bool:
    try:
        if mounts_path.is_file():
            for line in mounts_path.read_text(encoding="utf-8", errors="ignore").splitlines():
                parts = line.split()
                if len(parts) >= 3 and parts[1] == "/" and parts[2] == "btrfs":
                    return True
    except OSError:
        pass
    return False


def detect_environment_profile(
    *,
    env: dict[str, str] | None = None,
    os_release_path: Path = Path("/etc/os-release"),
    drm_root: Path = Path("/sys/class/drm"),
    mounts_path: Path = Path("/proc/mounts"),
) -> EnvironmentProfile:
    """Detect current Linux environment strictly read-only (zero writes, zero subprocesses)."""
    environ = dict(os.environ if env is None else env)
    distro_id, distro_name, id_like = _parse_os_release(os_release_path)

    pkg_mgr = "unknown"
    for cand in ("pacman", "apt", "dnf", "zypper"):
        if shutil.which(cand):
            pkg_mgr = cand
            break

    family = _detect_distro_family(distro_id, id_like, pkg_mgr)
    desktop = _detect_desktop_env(environ)
    session = _detect_display_session(environ)
    gpu = _detect_gpu_vendor(drm_root)

    if shutil.which("wpctl") or shutil.which("pw-cli") or Path(f"/run/user/{os.getuid()}/pipewire-0").exists():
        audio = "pipewire"
    elif shutil.which("pactl"):
        audio = "pulseaudio"
    elif shutil.which("aplay"):
        audio = "alsa"
    else:
        audio = "unknown"

    has_flatpak = bool(shutil.which("flatpak"))
    has_snapper = bool(shutil.which("snapper"))
    has_limine = bool(shutil.which("limine") or Path("/boot/limine.conf").exists() or Path("/boot/EFI/limine").exists())
    has_btrfs = _detect_btrfs(mounts_path)
    has_timeshift = bool(shutil.which("timeshift"))
    has_steam = bool(shutil.which("steam"))
    has_gamemode = bool(shutil.which("gamemoderun"))
    has_mangohud = bool(shutil.which("mangohud"))
    has_bluetoothctl = bool(shutil.which("bluetoothctl"))
    has_nmcli = bool(shutil.which("nmcli"))
    has_ufw = bool(shutil.which("ufw"))
    has_firewalld = bool(shutil.which("firewall-cmd"))

    platform_key = f"{distro_id}-{desktop}-{session}"
    return EnvironmentProfile(
        distro_id=distro_id,
        distro_name=distro_name,
        distro_family=family,
        desktop_env=desktop,
        display_session=session,
        package_manager=pkg_mgr,
        gpu_vendor=gpu,
        audio_stack=audio,
        has_flatpak=has_flatpak,
        has_snapper=has_snapper,
        has_limine=has_limine,
        has_btrfs=has_btrfs,
        has_timeshift=has_timeshift,
        has_steam=has_steam,
        has_gamemode=has_gamemode,
        has_mangohud=has_mangohud,
        has_bluetoothctl=has_bluetoothctl,
        has_nmcli=has_nmcli,
        has_ufw=has_ufw,
        has_firewalld=has_firewalld,
        platform_key=platform_key,
    )


def adapt_text_to_environment(text: str, profile: EnvironmentProfile) -> str:
    """Resolve dynamic environment placeholders inside a skill's Turkish text."""
    if not text or "{" not in text:
        return str(text or "")

    pkg_update_note = {
        "pacman": "tam sistem güncellemesi (kısmi yükseltme yapmadan)",
        "apt": "depo listesi yenileme ve sistem yükseltmesi",
        "dnf": "sistem paket yükseltmesi",
        "zypper": "dağıtım/paket yükseltmesi",
    }.get(profile.package_manager, "sistem paket güncellemesi")

    pkg_lock_note = {
        "pacman": "paket veritabanı kilidi (pacman kilit dosyası)",
        "apt": "APT/dpkg işlem kilidi",
        "dnf": "DNF işlem kilidi",
        "zypper": "Zypper işlem kilidi",
    }.get(profile.package_manager, "paket yöneticisi işlem kilidi")

    desktop_tools_note = (
        "Yaver'in KDE Plasma yapılandırma ve geri alma araçları"
        if profile.desktop_env == "kde"
        else f"{profile.desktop_label_tr} sistem ayarları (bu masaüstünde canlı otomasyon henüz doğrulanmadı)"
    )

    replacements = {
        "{distro_name}": profile.distro_name,
        "{desktop_label}": profile.desktop_label_tr,
        "{pkg_manager}": profile.pkg_manager_label_tr,
        "{pkg_update_note}": pkg_update_note,
        "{pkg_lock_note}": pkg_lock_note,
        "{gpu_stack}": profile.gpu_stack_label_tr,
        "{audio_stack}": profile.audio_stack_label_tr,
        "{snapshot_tool}": profile.snapshot_tool_label_tr,
        "{firewall_label}": profile.firewall_label_tr,
        "{desktop_tools}": desktop_tools_note,
    }
    out = str(text)
    for k, v in replacements.items():
        if k in out:
            out = out.replace(k, v)
    return out
