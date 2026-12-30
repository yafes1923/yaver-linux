# SPDX-License-Identifier: GPL-3.0-or-later
"""Kullanıcı alanı masaüstü başlatıcısı (paket içi; `python -m yaver_linux.desktop_entry`) (.desktop) ve uygulama simgesi kurulumu.

Not: Mevcut Yaver logosu (`assets/yaver-linux.png`, `assets/yaver-linux.svg`) değiştirilmez.
Logo kaynağı depo `assets/` veya paket içi `src/yaver_linux/assets/` kopyasıdır (bayt bayt aynı).
.desktop dosyası simge temasındaki adı (`Icon=yaver-linux`) kullanır; simgeler hicolor temasına
16–512 px, @2 HiDPI ve ölçeklenebilir SVG olarak kurulur. Böylece KDE menüsü, görev çubuğu ve
`desktop-entry=yaver-linux` ipucu taşıyan bildirimler aynı tema simgesini çözer.
"""
import argparse
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys

from .paths import PACKAGE_DIR, project_root

# Kaynak deposunda depo kökü, wheel kurulumunda $XDG_DATA_HOME/yaver-linux (``<kök>/yaver`` başlatıcısı).
ROOT = project_root()
PNG_SIZES = (16, 22, 24, 32, 48, 64, 96, 128, 256, 512)
ICON_NAME = "yaver-linux"
ASSET_DIRS = (ROOT / "assets", PACKAGE_DIR / "assets")
_DESKTOP_TEMPLATE = """[Desktop Entry]
Version=1.0
Type=Application
Name=Yaver Linux
GenericName=Masaüstü Asistanı
GenericName[tr]=Masaüstü Asistanı
Comment=Türkçe, yerel kontrol odaklı açık kaynak KDE masaüstü asistanı
Exec=yaver
Icon=yaver-linux
Terminal=false
StartupNotify=true
StartupWMClass=yaver-linux
Categories=Utility;
Keywords=asistan;yaver;linux;kde;yapay zeka;sesli asistan;
"""


def asset_path(name: str) -> Path:
    """Onaylı logo: önce depo `assets/`, yoksa paket içi `src/yaver_linux/assets/` kopyası."""
    for folder in ASSET_DIRS:
        candidate = folder / name
        if candidate.is_file():
            return candidate
    return ASSET_DIRS[0] / name
HIDPI_2X_SIZES = (16, 22, 24, 32, 48, 64, 128, 256)


def _icon_render_targets(xdg_data: Path) -> list[tuple[int, Path]]:
    targets: list[tuple[int, Path]] = []
    for sz in PNG_SIZES:
        targets.append((sz, xdg_data / f"icons/hicolor/{sz}x{sz}/apps/yaver-linux.png"))
    for base_sz in HIDPI_2X_SIZES:
        targets.append((base_sz * 2, xdg_data / f"icons/hicolor/{base_sz}x{base_sz}@2/apps/yaver-linux.png"))
    return targets


def _render_png_icons(icon_src: Path, xdg_data: Path) -> list[Path]:
    created: list[Path] = []
    png_master = asset_path("yaver-linux.png")
    targets = _icon_render_targets(xdg_data)
    if png_master.is_file():
        try:
            from PIL import Image
            with Image.open(png_master) as opened:
                base = opened.convert("RGBA")
                for px_sz, dst in targets:
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    img = base if base.size == (px_sz, px_sz) else base.resize((px_sz, px_sz), Image.Resampling.LANCZOS)
                    img.save(dst, "PNG", optimize=True)
                    os.chmod(dst, 0o644)
                    created.append(dst)
            return created
        except Exception:
            pass
        try:
            os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
            from PySide6.QtCore import Qt
            from PySide6.QtGui import QImage
            qimg = QImage(str(png_master))
            if not qimg.isNull():
                for px_sz, dst in targets:
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    qimg.scaled(px_sz, px_sz, Qt.KeepAspectRatio, Qt.SmoothTransformation).save(str(dst), "PNG")
                    os.chmod(dst, 0o644)
                    created.append(dst)
                return created
        except Exception:
            pass
        if shutil.which("ffmpeg"):
            for px_sz, dst in targets:
                dst.parent.mkdir(parents=True, exist_ok=True)
                res = subprocess.run(
                    ["ffmpeg", "-y", "-loglevel", "error", "-i", str(png_master),
                     "-vf", f"scale={px_sz}:{px_sz}:flags=lanczos", str(dst)],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False,
                )
                if res.returncode == 0 and dst.is_file():
                    os.chmod(dst, 0o644)
                    created.append(dst)
            if created:
                return created
    try:
        os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
        from PySide6.QtGui import QGuiApplication, QIcon
        QGuiApplication.instance() or QGuiApplication(["yaver-icon-gen"])
        icon_large = QIcon(str(icon_src))
        if icon_large.isNull():
            return created
        for px_sz, dst in targets:
            dst.parent.mkdir(parents=True, exist_ok=True)
            pm = icon_large.pixmap(px_sz, px_sz)
            if not pm.isNull():
                pm.save(str(dst), "PNG")
                os.chmod(dst, 0o644)
                created.append(dst)
    except Exception:
        pass
    return created


def install_user_desktop(data_home: Path | None = None, exec_path: Path | None = None) -> tuple[Path, Path]:
    xdg_data = data_home or Path(os.environ.get("XDG_DATA_HOME", "") or (Path.home() / ".local/share"))
    apps_dir = xdg_data / "applications"
    icons_dir = xdg_data / "icons/hicolor/scalable/apps"
    apps_dir.mkdir(parents=True, exist_ok=True)
    icons_dir.mkdir(parents=True, exist_ok=True)

    icon_src = asset_path("yaver-linux.svg")
    desktop_src = ROOT / "packaging/yaver-linux.desktop"
    if not icon_src.is_file():
        raise FileNotFoundError("Yaver logosu (assets/ veya src/yaver_linux/assets/yaver-linux.svg) bulunamadı.")

    svg_dst = icons_dir / "yaver-linux.svg"
    shutil.copy2(icon_src, svg_dst)
    os.chmod(svg_dst, 0o644)
    _render_png_icons(icon_src, xdg_data)

    png_512 = xdg_data / "icons/hicolor/512x512/apps/yaver-linux.png"
    icon_dst = png_512 if png_512.is_file() else svg_dst
    os.chmod(icon_dst, 0o600)

    if data_home is None and os.environ.get("YAVER_ISOLATED_TEST") != "1":
        try:
            local_bin = Path.home() / ".local/bin"
            local_bin.mkdir(parents=True, exist_ok=True)
            link_path = local_bin / "yaver"
            target_launcher = (ROOT / "yaver").absolute()
            if link_path.is_symlink() or not link_path.exists():
                if link_path.is_symlink():
                    link_path.unlink()
                link_path.symlink_to(target_launcher)
        except OSError:
            pass

    if exec_path is None and not (ROOT / "yaver").is_file():
        from .paths import ensure_installed_layout
        ensure_installed_layout(ROOT)
    resolved_exec = (exec_path or (ROOT / "yaver")).absolute()
    quoted = str(resolved_exec).replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%")
    exec_line = f'"{quoted}" -m yaver_linux' if resolved_exec.name.startswith("python") else f'"{quoted}"'
    content = desktop_src.read_text(encoding="utf-8") if desktop_src.is_file() else _DESKTOP_TEMPLATE
    lines = [
        f"Exec={exec_line}" if line.startswith("Exec=") else
        f"Icon={ICON_NAME}" if line.startswith("Icon=") else
        line
        for line in content.splitlines()
    ]
    lines.append("Path=" + str(ROOT))
    desktop_dst = apps_dir / "yaver-linux.desktop"
    desktop_dst.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.chmod(desktop_dst, 0o600)

    if data_home is None and os.environ.get("YAVER_ISOLATED_TEST") != "1":
        cache_home = Path(os.environ.get("XDG_CACHE_HOME", "") or (Path.home() / ".cache"))
        kde_icon_cache = cache_home / "icon-cache.kcache"
        try:
            if kde_icon_cache.is_file():
                kde_icon_cache.unlink()
        except OSError:
            pass
        for cmd in (
            ["update-desktop-database", str(apps_dir)],
            ["gtk-update-icon-cache", "-f", "-t", str(xdg_data / "icons/hicolor")],
            ["kbuildsycoca6", "--noincremental"],
        ):
            if shutil.which(cmd[0]):
                subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)

    return desktop_dst, icon_dst


def _entry_target(entry: Path) -> Path | None:
    """Menü kaydındaki Exec satırının gösterdiği program (okunamazsa None)."""
    try:
        for line in entry.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("Exec="):
                words = shlex.split(line[5:])
                return Path(words[0].replace("%%", "%")) if words else None
    except (OSError, ValueError):
        pass
    return None


def user_desktop_missing(data_home: Path | None = None) -> bool:
    """Uygulama menüsünde Yaver simgesi yok mu ya da artık var olmayan bir programı mı gösteriyor.

    Kullanıcının elle düzenlediği ya da gizlediği, çalışan bir kayıt eksik sayılmaz.
    """
    xdg_data = data_home or Path(os.environ.get("XDG_DATA_HOME", "") or (Path.home() / ".local/share"))
    entry = xdg_data / "applications" / "yaver-linux.desktop"
    if not entry.is_file():
        return True
    target = _entry_target(entry)
    if target is not None and target.is_absolute() and not target.exists():
        return True
    icons = xdg_data / "icons/hicolor"
    return not ((icons / "scalable/apps/yaver-linux.svg").is_file() or (icons / "512x512/apps/yaver-linux.png").is_file())


def user_desktop_dir() -> Path | None:
    """Kullanıcının masaüstü klasörü (ör. ~/Masaüstü); yoksa ya da kapatılmışsa None."""
    home = Path.home()
    folder = home / "Desktop"
    config = Path(os.environ.get("XDG_CONFIG_HOME", "") or (home / ".config")) / "user-dirs.dirs"
    try:
        for line in config.read_text(encoding="utf-8").splitlines():
            if line.strip().startswith("XDG_DESKTOP_DIR="):
                value = line.split("=", 1)[1].strip().strip('"')
                folder = home / value[6:] if value.startswith("$HOME/") else home if value == "$HOME" else Path(value)
    except (OSError, UnicodeDecodeError):
        pass
    return folder if folder.is_absolute() and folder.is_dir() and folder.resolve() != home.resolve() else None


def _shortcut_marker(data_home: Path | None = None) -> Path:
    xdg_data = data_home or Path(os.environ.get("XDG_DATA_HOME", "") or (Path.home() / ".local/share"))
    return xdg_data / "yaver-linux" / "masaustu-kisayolu.eklendi"


def desktop_shortcut_pending(data_home: Path | None = None) -> bool:
    """Masaüstü kısayolu daha önce hiç eklenmedi mi? Kullanıcı sildiyse yeniden eklenmez."""
    return not _shortcut_marker(data_home).exists() and user_desktop_dir() is not None


def add_desktop_shortcut(data_home: Path | None = None) -> bool:
    """Menü kaydını masaüstüne bir kez kopyalar; aynı adlı dosya varsa dokunmaz. Eklediyse True."""
    marker, folder = _shortcut_marker(data_home), user_desktop_dir()
    entry = marker.parents[1] / "applications" / "yaver-linux.desktop"
    if marker.exists() or folder is None or not entry.is_file():
        return False
    shortcut = folder / "yaver-linux.desktop"
    added = not os.path.lexists(shortcut)
    if added:
        shutil.copyfile(entry, shortcut)
        os.chmod(shortcut, 0o755)  # KDE, çalıştırma izni olan kısayolu sormadan açar
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.touch()
    return added


def ensure_user_desktop(data_home: Path | None = None) -> bool:
    """Menü kaydı, simge ya da (ilk kez) masaüstü kısayolu eksikse kurar; tamamsa dokunmaz. Kurduysa True."""
    missing = user_desktop_missing(data_home)
    if missing:
        install_user_desktop(data_home)
    return add_desktop_shortcut(data_home) or missing


def ensure_user_desktop_in_background() -> bool:
    """Açılışta çağrılır: denetim anlıktır, eksikse kurulum ayrı süreçte yapılır ve pencereyi bekletmez.

    0.1.0'ın güncelleyicisi `kur.sh`i `--no-desktop` ile çalıştırdığından eksik simgeyi yeni sürüm tamamlar.
    """
    if os.environ.get("YAVER_ISOLATED_TEST") == "1" or os.environ.get("YAVER_NO_DESKTOP_SIDE_EFFECTS") == "1" \
            or os.environ.get("YAVER_DESKTOP_SIDE_EFFECTS") == "0":
        return False
    try:
        if not user_desktop_missing() and not desktop_shortcut_pending():
            return False
        env = dict(os.environ)
        env["PYTHONPATH"] = os.pathsep.join(filter(None, (str(PACKAGE_DIR.parent), env.get("PYTHONPATH", ""))))
        env["QT_QPA_PLATFORM"] = "offscreen"
        subprocess.Popen([sys.executable, "-m", "yaver_linux.desktop_entry", "--ensure"], env=env, start_new_session=True,
                         stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except OSError:
        return False


def main() -> int:
    parser = argparse.ArgumentParser(description="Yaver Linux kullanıcı masaüstü başlatıcısı ve simge kurulumu")
    parser.add_argument("--data-home", type=Path, help="Özel XDG veri dizini")
    parser.add_argument("--exec-path", type=Path, help="Çalıştırılacak ikili veya Python yolu")
    parser.add_argument("--ensure", action="store_true", help="Yalnız eksikse kur; tamamsa hiçbir şeye dokunma")
    args = parser.parse_args()
    if args.ensure:
        print("Kuruldu" if ensure_user_desktop(args.data_home) else "Uygulama simgesi zaten var")
        return 0
    desktop_dst, icon_dst = install_user_desktop(args.data_home, args.exec_path)
    print(f"Kuruldu:\n- {desktop_dst}\n- {icon_dst}")
    if args.data_home is None and os.environ.get("YAVER_ISOLATED_TEST") != "1" and add_desktop_shortcut():
        print("- Masaüstü kısayolu")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
