"""The distribution's own packages Yaver leans on: what each is called here, whether it is there, and installing the missing ones
after the user pressed the button and gave the password in the system's own window.

Nothing here can be reached by a model. The package names are fixed below, the program that runs as root is the distribution's
package manager at its own path, and no text from anywhere else becomes part of the command.
"""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path
from typing import Callable

PKEXEC = "/usr/bin/pkexec"
# need: (what the user reads, {package manager: packages})
NEEDS: dict[str, tuple[str, dict[str, tuple[str, ...]]]] = {
    "keys": ("Güvenli anahtar deposu aracı", {"pacman": ("libsecret",), "apt": ("libsecret-tools",), "dnf": ("libsecret",)}),
    "sandbox": ("Yalıtım araçları", {m: ("bubblewrap", "xdg-dbus-proxy") for m in ("pacman", "apt", "dnf")}),
    "portal": ("KDE ekran ve girdi izni", {m: ("xdg-desktop-portal-kde",) for m in ("pacman", "apt", "dnf")}),
    "screen": ("Ekran görüntüsü aktarımı", {
        "pacman": ("gstreamer", "gst-plugins-base", "gst-plugin-pipewire"),
        "apt": ("gstreamer1.0-tools", "gstreamer1.0-plugins-base", "gstreamer1.0-pipewire"),
        "dnf": ("gstreamer1", "gstreamer1-plugins-base", "pipewire-gstreamer")}),
    "download": ("İndirme aracı", {m: ("curl",) for m in ("pacman", "apt", "dnf")}),
    "smart": ("Disk sağlığı aracı (SATA)", {m: ("smartmontools",) for m in ("pacman", "apt", "dnf")}),
    "clamav": ("ClamAV imza motoru", {"pacman": ("clamav",), "apt": ("clamav", "clamav-freshclam"), "dnf": ("clamav", "clamav-freshclam")}),
}
_COMMANDS = {"pacman": ("/usr/bin/pacman", "-S", "--needed", "--noconfirm", "--"),
             "apt": ("/usr/bin/apt-get", "install", "-y", "--"),
             "dnf": ("/usr/bin/dnf", "install", "-y", "--")}
_SHOWN = {"pacman": "sudo pacman -S --needed", "apt": "sudo apt install", "dnf": "sudo dnf install"}


def manager() -> str:
    from .system_info import software_info
    try:
        name = software_info()["packageManager"]
    except OSError:
        return ""
    return name if name in _COMMANDS else ""


def _gst_plugin(name: str) -> bool:
    return any(any(Path(root).glob(f"libgst{name}*.so")) for root in (
        "/usr/lib/gstreamer-1.0", "/usr/lib64/gstreamer-1.0", *map(str, Path("/usr/lib").glob("*-linux-gnu/gstreamer-1.0"))))


def present(need: str) -> bool:
    """Looks for what the package brings, not for the package's name or for one distribution's folder."""
    if need == "keys":
        return bool(shutil.which("secret-tool"))
    if need == "sandbox":
        from .providers.secret_bus import SecretBus
        return bool(shutil.which("bwrap") and SecretBus._program())
    if need == "portal":
        return Path("/usr/share/xdg-desktop-portal/portals/kde.portal").is_file()
    if need == "screen":
        return os.access("/usr/bin/gst-launch-1.0", os.X_OK) and _gst_plugin("pipewire") and _gst_plugin("videoconvert")
    if need == "download":
        return bool(shutil.which("curl") or shutil.which("wget"))
    if need == "smart":
        return bool(shutil.which("smartctl", path=os.environ.get("PATH", "") + ":/usr/sbin:/sbin"))
    if need == "clamav":
        return bool(shutil.which("clamscan"))
    raise KeyError(need)


def packages(need: str, name: str | None = None) -> tuple[str, ...]:
    return NEEDS[need][1].get(manager() if name is None else name, ())


def shown_command(need: str, name: str | None = None) -> str:
    """The same installation for a terminal; empty where the package names are not known."""
    name = manager() if name is None else name
    names = packages(need, name)
    return f"{_SHOWN[name]} {' '.join(names)}" if names else ""


def can_install(need: str) -> bool:
    name = manager()
    return bool(packages(need, name)) and os.access(PKEXEC, os.X_OK) and os.access(_COMMANDS[name][0], os.X_OK)


def install(need: str, progress: Callable[[float, str], None], *, run=subprocess.Popen) -> tuple[bool, str]:
    """Asks for the password in the system's window and installs. Once it began it is left to finish: a package manager
    stopped halfway leaves the system broken."""
    label, name = NEEDS[need][0], manager()
    if not can_install(need):
        return False, f"{label}: bu dağıtımın paket yöneticisi tanınmadı; paketi dağıtımınızın yazılım merkezinden kurun."
    progress(0.1, f"{label}: sistem penceresinde parolanız bekleniyor…")
    try:
        proc = run([PKEXEC, *_COMMANDS[name], *packages(need, name)], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                   stderr=subprocess.STDOUT, text=True, errors="replace", env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", **{
                       k: os.environ[k] for k in ("DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR", "XDG_SESSION_ID") if k in os.environ}})
    except OSError as exc:
        return False, f"{label} kurulamadı: {exc}"
    last, seen = "", 0
    for line in proc.stdout:
        if line := " ".join(line.split())[:120]:
            last, seen = line, seen + 1
            progress(min(0.9, 0.2 + seen * 0.02), f"{label}: {line}")
    code = proc.wait()
    if present(need):
        return True, f"{label} kuruldu."
    if code in (126, 127) and not seen:
        return False, f"{label} kurulmadı: sistem yetkilendirmesi verilmedi."
    hint = " Paket listesi eski olabilir: önce “sudo apt update” çalıştırın." if name == "apt" else ""
    return False, f"{label} kurulamadı: {last or f'çıkış kodu {code}'}.{hint}"
