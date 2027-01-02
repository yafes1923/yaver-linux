"""The distribution's own packages Yaver leans on: what each is called here, whether it is there, and installing the missing ones
after the user pressed the button and gave the password in the system's own window.

Nothing here can be reached by a model. The package names are fixed below, the program that runs as root is the distribution's
package manager at its own path, and no text from anywhere else becomes part of the command.
"""
from __future__ import annotations

import os
import platform
import shlex
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Callable

PKEXEC = "/usr/bin/pkexec"
# need: (what the user reads, {package manager: packages})
NEEDS: dict[str, tuple[str, dict[str, tuple[str, ...]]]] = {
    # Debian ships the program that opens the password window apart from polkit; without it nothing else here can be installed.
    "admin": ("Parola penceresi", {"pacman": ("polkit",), "apt": ("pkexec",), "dnf": ("polkit",)}),
    "keys": ("Güvenli anahtar deposu aracı", {"pacman": ("libsecret",), "apt": ("libsecret-tools",), "dnf": ("libsecret",)}),
    "sandbox": ("Yalıtım araçları", {m: ("bubblewrap", "xdg-dbus-proxy") for m in ("pacman", "apt", "dnf")}),
    "portal": ("KDE ekran ve girdi izni", {m: ("xdg-desktop-portal-kde",) for m in ("pacman", "apt", "dnf")}),
    "screen": ("Ekran görüntüsü aktarımı", {
        "pacman": ("gstreamer", "gst-plugins-base", "gst-plugin-pipewire"),
        "apt": ("gstreamer1.0-tools", "gstreamer1.0-plugins-base", "gstreamer1.0-pipewire"),
        "dnf": ("gstreamer1", "gstreamer1-plugins-base", "pipewire-gstreamer")}),
    "download": ("İndirme aracı", {m: ("curl",) for m in ("pacman", "apt", "dnf")}),
    "signature": ("Sürüm imzası doğrulama", {m: ("openssl",) for m in ("pacman", "apt", "dnf")}),
    "notify": ("Masaüstü bildirimleri", {"pacman": ("libnotify",), "apt": ("libnotify-bin",), "dnf": ("libnotify",)}),
    "media": ("Ses ve video işleme", {"pacman": ("ffmpeg",), "apt": ("ffmpeg",), "dnf": ("ffmpeg-free",)}),
    "audio": ("Ses aygıtı denetimi", {"pacman": ("libpulse",), "apt": ("pulseaudio-utils",), "dnf": ("pulseaudio-utils",)}),
    "clipboard": ("Pano", {m: ("wl-clipboard",) for m in ("pacman", "apt", "dnf")}),
    "access": ("Pencere içeriğini okuma", {m: ("at-spi2-core",) for m in ("pacman", "apt", "dnf")}),
    "desktop": ("Masaüstü hizmetlerine bağlanma", {"pacman": ("glib2",), "apt": ("libglib2.0-bin",), "dnf": ("glib2",)}),
    "pdf": ("PDF metni okuma", {"pacman": ("poppler",), "apt": ("poppler-utils",), "dnf": ("poppler-utils",)}),
    "apps": ("Uygulama kurma ve kaldırma", {"pacman": ("python-gobject",), "apt": ("python3-gi", "packagekit"), "dnf": ("python3-gobject", "PackageKit")}),
    "smart": ("Disk sağlığı aracı (SATA)", {m: ("smartmontools",) for m in ("pacman", "apt", "dnf")}),
    "clamav": ("ClamAV imza motoru", {"pacman": ("clamav",), "apt": ("clamav", "clamav-freshclam"), "dnf": ("clamav", "clamav-freshclam")}),
}
# What a normal installation cannot do without; the rest is asked for where it is used.
REQUIRED = ("admin", "signature", "keys", "sandbox", "portal", "screen", "download", "notify", "media", "audio", "clipboard", "access", "desktop", "pdf", "apps")
# Without any of these not even a minimal installation works as it should.
MINIMAL = ("admin", "keys", "sandbox", "portal", "screen")
_PROGRAMS = {"signature": ("openssl",), "notify": ("notify-send",), "media": ("ffmpeg", "ffprobe"), "audio": ("pactl",),
             "clipboard": ("wl-copy", "wl-paste"), "desktop": ("gdbus", "gio"), "pdf": ("pdftotext",)}
# What to look for where the package names are not known.
_LOOK_FOR = {**_PROGRAMS, "admin": ("pkexec",), "keys": ("secret-tool",), "sandbox": ("bwrap", "xdg-dbus-proxy"),
             "portal": ("xdg-desktop-portal-kde",), "screen": ("gst-launch-1.0", "GStreamer PipeWire eklentisi"), "download": ("curl",),
             "access": ("at-spi2-core",), "apps": ("PyGObject", "PackageKit")}
# A derivative names its base in ID_LIKE; the best known ones are also recognised without it.
_FAMILIES = (("pacman", {"arch", "cachyos", "manjaro", "endeavouros"}), ("apt", {"debian", "ubuntu", "linuxmint", "pop", "zorin", "neon"}),
             ("dnf", {"fedora", "rhel"}))
_COMMANDS = {"pacman": ("/usr/bin/pacman", "-S", "--needed", "--noconfirm", "--"),
             "apt": ("/usr/bin/apt-get", "install", "-y", "--"),
             "dnf": ("/usr/bin/dnf", "install", "-y", "--")}
_SHOWN = {"pacman": "sudo pacman -S --needed", "apt": "sudo apt install", "dnf": "sudo dnf install"}


def family_manager(release: dict[str, str]) -> str:
    """The package manager an os-release belongs to; empty when it is not one of the known families."""
    names = {release.get("ID", ""), *release.get("ID_LIKE", "").split()}
    return next((name for name, family in _FAMILIES if names & family), "")


def manager() -> str:
    """Also runs in the installer, before Yaver's own Python packages are there."""
    try:
        release = platform.freedesktop_os_release()
    except OSError:
        return ""
    name = family_manager(release)
    return name if name and os.access(_COMMANDS[name][0], os.X_OK) else ""


def _gst_plugin(name: str) -> bool:
    return any(any(Path(root).glob(f"libgst{name}*.so")) for root in (
        "/usr/lib/gstreamer-1.0", "/usr/lib64/gstreamer-1.0", *map(str, Path("/usr/lib").glob("*-linux-gnu/gstreamer-1.0"))))


def present(need: str) -> bool:
    """Looks for what the package brings, not for the package's name or for one distribution's folder."""
    if need in _PROGRAMS:
        return all(shutil.which(name) for name in _PROGRAMS[need])
    if need == "apps":
        return any(any(Path("/usr").glob(f"{lib}/python3*/*-packages/gi")) for lib in ("lib", "lib64")) and (
            manager() == "pacman" or Path("/usr/share/dbus-1/system-services/org.freedesktop.PackageKit.service").is_file())
    if need == "admin":
        return os.access(PKEXEC, os.X_OK)
    if need == "access":
        return any(any(Path(root).glob(name)) for root in ("/usr/lib", "/usr/lib64", "/usr/libexec")
                   for name in ("at-spi*bus-launcher", "at-spi2-core/at-spi-bus-launcher"))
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


def _as_root(command: list[str], terminal: bool) -> list[str]:
    """The system's own password window; where that is not installed yet, the terminal asks. Empty: no way."""
    if os.access(PKEXEC, os.X_OK):
        return [PKEXEC, *command]
    if terminal and (sudo := shutil.which("sudo")):
        return [sudo, "--", *command]
    if terminal and (su := shutil.which("su")):
        return [su, "-", "root", "-c", shlex.join(command)]
    return []


def can_install(need: str, terminal: bool = False) -> bool:
    name = manager()
    return bool(packages(need, name)) and bool(_as_root([], terminal)) and os.access(_COMMANDS[name][0], os.X_OK)


def command_for(needs: list[str]) -> str:
    """One line for a terminal that installs all of these; empty where the package names are not known."""
    name = manager()
    names = list(dict.fromkeys(p for need in needs for p in packages(need, name)))
    return f"{_SHOWN[name]} {' '.join(names)}" if names else ""


def look_for(needs: list[str]) -> str:
    """The same parts by package name, or by program name on a distribution whose package names are not known."""
    name = manager()
    return ", ".join(dict.fromkeys(p for need in needs for p in (packages(need, name) or _LOOK_FOR.get(need, ()))))


def sandbox_works() -> bool:
    """Being installed is not enough: Ubuntu 24.04 and what is built on it can keep bwrap from starting."""
    try:
        return subprocess.run(["bwrap", "--ro-bind", "/usr", "/usr", "--symlink", "usr/bin", "/bin", "--symlink", "usr/lib", "/lib",
                               "--symlink", "usr/lib64", "/lib64", "--unshare-all", "--die-with-parent", "/usr/bin/true"],
                              stdin=subprocess.DEVNULL, capture_output=True, timeout=10).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def missing() -> list[str]:
    """Required parts that are not there. The KDE screen permission only counts on a KDE desktop."""
    kde = "KDE" in os.environ.get("XDG_CURRENT_DESKTOP", "").upper()
    return [need for need in REQUIRED if (kde or need != "portal") and not present(need)]


def install(need: str, progress: Callable[[float, str], None], *, run=subprocess.Popen) -> tuple[bool, str]:
    return install_all([need], progress, run=run)


def install_all(needs: list[str], progress: Callable[[float, str], None], *, run=subprocess.Popen, terminal: bool = False) -> tuple[bool, str]:
    """Asks for the password once, in the system's window, and installs. Once it began it is left to finish: a package manager
    stopped halfway leaves the system broken."""
    name = manager()
    label = NEEDS[needs[0]][0] if len(needs) == 1 else f"{len(needs)} sistem parçası"
    if name and not _as_root([], terminal):
        return False, f"{label}: parola penceresi (pkexec) kurulu değil. Terminalde çalıştırın: {command_for(list(dict.fromkeys(['admin', *needs])))}"
    if not all(can_install(need, terminal) for need in needs):
        return False, f"{label}: bu dağıtımın paket yöneticisi tanınmadı; paketi dağıtımınızın yazılım merkezinden kurun."
    wanted = list(dict.fromkeys(p for need in needs for p in packages(need, name)))
    asks = not os.access(PKEXEC, os.X_OK)
    progress(0.1, f"{label}: {'terminalde' if asks else 'sistem penceresinde'} parolanız bekleniyor…")
    try:
        proc = run(_as_root([*_COMMANDS[name], *wanted], terminal), stdin=None if asks else subprocess.DEVNULL, stdout=subprocess.PIPE,
                   stderr=subprocess.STDOUT, text=True, errors="replace", env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", **{
                       k: os.environ[k] for k in ("TERM", "DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR", "XDG_SESSION_ID") if k in os.environ}})
    except OSError as exc:
        return False, f"{label} kurulamadı: {exc}"
    last, seen = "", 0
    for line in proc.stdout:
        if line := " ".join(line.split())[:120]:
            last, seen = line, seen + 1
            progress(min(0.9, 0.2 + seen * 0.02), f"{label}: {line}")
    code = proc.wait()
    left = [need for need in needs if not present(need)]
    if not left:
        return True, f"{label} kuruldu."
    if code in (126, 127) and not seen:
        return False, f"{label} kurulmadı: sistem yetkilendirmesi verilmedi."
    hint = {"apt": " Paket listesi eski olabilir: önce “sudo apt update” çalıştırın.",
            "pacman": " Paket listesi eski olabilir: önce sistemi “sudo pacman -Syu” ile güncelleyin."}.get(name, "")
    which = "" if len(needs) == 1 else " (" + ", ".join(NEEDS[need][0] for need in left) + ")"
    return False, f"{label} kurulamadı{which}: {last or f'çıkış kodu {code}'}.{hint}"


def main(args: list[str]) -> int:
    """For kur.sh: `durum` lists every required part, `kur` installs the missing ones, `eksik` names them for the last line and
    `komut` installs them from a terminal. `minimal` as the second word looks only at what a minimal installation needs."""
    left = missing()
    if args[1:] == ["minimal"]:
        left = [need for need in left if need in MINIMAL]
    if args[1:] in (["minimal"], ["normal"]):
        args = args[:1]
    if args == ["durum"]:
        for need in REQUIRED:
            if need in left or present(need):
                print("eksik" if need in left else "var", " ".join(packages(need)) or "-", NEEDS[need][0], sep="\t")
    elif args == ["kur"]:
        ok, said = install_all(left, lambda _part, text: print("    " + text, flush=True), terminal=sys.stdin.isatty()) if left else (True, "Eksik sistem paketi yok.")
        print("  " + said)
        return 0 if ok else 1
    elif args == ["eksik"]:
        names = [NEEDS[need][0] for need in left]
        if "sandbox" not in left and not sandbox_works():
            names.append("Yalıtım araçları (kurulu, ama bu sistemde çalışmıyor)")
        print(", ".join(names))
    elif args == ["komut"]:
        print(command_for(left))
    else:
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
