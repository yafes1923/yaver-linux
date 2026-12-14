"""Install or remove the user-local desktop launcher and application icon."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess


ROOT = Path(__file__).resolve().parents[1]
PNG_SIZES = (16, 24, 32, 48, 128, 256, 512)


def _render_png_icons(icon_src: Path, xdg_data: Path, small_icon_src: Path | None = None) -> list[Path]:
    created: list[Path] = []
    png_master = ROOT / 'assets/yaver-linux.png'
    if png_master.is_file():
        try:
            from PIL import Image
            base = Image.open(png_master).convert('RGBA')
            for sz in PNG_SIZES:
                out_dir = xdg_data / f'icons/hicolor/{sz}x{sz}/apps'
                out_dir.mkdir(parents=True, exist_ok=True)
                dst = out_dir / 'yaver-linux.png'
                base.resize((sz, sz), Image.Resampling.LANCZOS).save(dst, 'PNG', optimize=True)
                os.chmod(dst, 0o644)
                created.append(dst)
            return created
        except Exception:
            pass
        try:
            os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
            from PySide6.QtCore import Qt
            from PySide6.QtGui import QImage
            qimg = QImage(str(png_master))
            if not qimg.isNull():
                for sz in PNG_SIZES:
                    out_dir = xdg_data / f'icons/hicolor/{sz}x{sz}/apps'
                    out_dir.mkdir(parents=True, exist_ok=True)
                    dst = out_dir / 'yaver-linux.png'
                    qimg.scaled(sz, sz, Qt.KeepAspectRatio, Qt.SmoothTransformation).save(str(dst), 'PNG')
                    os.chmod(dst, 0o644)
                    created.append(dst)
                return created
        except Exception:
            pass
        if shutil.which('ffmpeg'):
            for sz in PNG_SIZES:
                out_dir = xdg_data / f'icons/hicolor/{sz}x{sz}/apps'
                out_dir.mkdir(parents=True, exist_ok=True)
                dst = out_dir / 'yaver-linux.png'
                res = subprocess.run(
                    ['ffmpeg', '-y', '-loglevel', 'error', '-i', str(png_master), '-vf', f'scale={sz}:{sz}:flags=lanczos', str(dst)],
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False,
                )
                if res.returncode == 0 and dst.is_file():
                    os.chmod(dst, 0o644)
                    created.append(dst)
            if created:
                return created
    try:
        os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
        from PySide6.QtGui import QGuiApplication, QIcon
        app = QGuiApplication.instance() or QGuiApplication(['yaver-icon-gen'])
        icon_large = QIcon(str(icon_src))
        if icon_large.isNull():
            return created
        for sz in PNG_SIZES:
            out_dir = xdg_data / f'icons/hicolor/{sz}x{sz}/apps'
            out_dir.mkdir(parents=True, exist_ok=True)
            dst = out_dir / 'yaver-linux.png'
            pm = icon_large.pixmap(sz, sz)
            if not pm.isNull():
                pm.save(str(dst), 'PNG')
                os.chmod(dst, 0o644)
                created.append(dst)
    except Exception:
        pass
    return created


def install_user_desktop(data_home: Path | None = None, exec_path: Path | None = None) -> tuple[Path, Path]:
    xdg_data = data_home or Path(os.environ.get('XDG_DATA_HOME', '') or (Path.home() / '.local/share'))
    apps_dir = xdg_data / 'applications'
    icons_dir = xdg_data / 'icons/hicolor/scalable/apps'
    apps_dir.mkdir(parents=True, exist_ok=True)
    icons_dir.mkdir(parents=True, exist_ok=True)

    icon_src = ROOT / 'assets/yaver-linux.svg'
    small_icon_src = ROOT / 'assets/yaver-linux-small.svg'
    desktop_src = ROOT / 'packaging/yaver-linux.desktop'
    if not icon_src.is_file() or not desktop_src.is_file():
        raise FileNotFoundError('assets/yaver-linux.svg veya packaging/yaver-linux.desktop bulunamadı.')

    icon_dst = icons_dir / 'yaver-linux.svg'
    shutil.copy2(icon_src, icon_dst)
    os.chmod(icon_dst, 0o600)
    _render_png_icons(icon_src, xdg_data, small_icon_src=small_icon_src)

    # Keep a stable user-local CLI/launcher symlink (~/.local/bin/yaver) when installing to default XDG
    if data_home is None:
        try:
            local_bin = Path.home() / '.local/bin'
            local_bin.mkdir(parents=True, exist_ok=True)
            link_path = local_bin / 'yaver'
            target_launcher = (ROOT / 'yaver').absolute()
            if link_path.is_symlink() or not link_path.exists():
                if link_path.is_symlink():
                    link_path.unlink()
                link_path.symlink_to(target_launcher)
        except OSError:
            pass

    # The project launcher resolves its own directory and venv, so updates to
    # src/ are used immediately even when KDE starts it from another directory.
    resolved_exec = (exec_path or (ROOT / 'yaver')).absolute()
    quoted = str(resolved_exec).replace('\\', '\\\\').replace('"', '\\"').replace('%', '%%')
    exec_line = f'"{quoted}" -m yaver_linux' if resolved_exec.name.startswith('python') else f'"{quoted}"'
    content = desktop_src.read_text(encoding='utf-8')
    lines = [
        f'Exec={exec_line}' if line.startswith('Exec=') else
        f'Icon={icon_dst}' if line.startswith('Icon=') else
        line
        for line in content.splitlines()
    ]
    lines.append('Path=' + str(ROOT))
    desktop_dst = apps_dir / 'yaver-linux.desktop'
    desktop_dst.write_text('\n'.join(lines) + '\n', encoding='utf-8')
    os.chmod(desktop_dst, 0o600)

    # Refresh desktop & icon caches cleanly (only when installing into user's real XDG data home)
    if data_home is None and os.environ.get('YAVER_ISOLATED_TEST') != '1':
        for cmd in (
            ['update-desktop-database', str(apps_dir)],
            ['gtk-update-icon-cache', '-f', '-t', str(xdg_data / 'icons/hicolor')],
            ['kbuildsycoca6', '--noincremental'],
        ):
            if shutil.which(cmd[0]):
                subprocess.run(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=False)

    return desktop_dst, icon_dst


def main() -> int:
    parser = argparse.ArgumentParser(description='Yaver Linux kullanıcı masaüstü başlatıcısı ve simge kurulumu')
    parser.add_argument('--data-home', type=Path, help='Özel XDG veri dizini')
    parser.add_argument('--exec-path', type=Path, help='Çalıştırılacak ikili veya Python yolu')
    args = parser.parse_args()
    desktop_dst, icon_dst = install_user_desktop(args.data_home, args.exec_path)
    print(f'Kuruldu:\n- {desktop_dst}\n- {icon_dst}')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
