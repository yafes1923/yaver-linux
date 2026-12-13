"""Install or remove the user-local desktop launcher and application icon."""
import argparse
import os
from pathlib import Path
import shutil
import stat


ROOT = Path(__file__).resolve().parents[1]


def install_user_desktop(data_home: Path | None = None, exec_path: Path | None = None) -> tuple[Path, Path]:
    xdg_data = data_home or Path(os.environ.get('XDG_DATA_HOME', '') or (Path.home() / '.local/share'))
    apps_dir = xdg_data / 'applications'
    icons_dir = xdg_data / 'icons/hicolor/scalable/apps'
    icons_png_dir = xdg_data / 'icons/hicolor/512x512/apps'
    apps_dir.mkdir(parents=True, exist_ok=True)
    icons_dir.mkdir(parents=True, exist_ok=True)
    icons_png_dir.mkdir(parents=True, exist_ok=True)

    icon_src = ROOT / 'assets/yaver-linux.svg'
    desktop_src = ROOT / 'packaging/yaver-linux.desktop'
    if not icon_src.is_file() or not desktop_src.is_file():
        raise FileNotFoundError('assets/yaver-linux.svg veya packaging/yaver-linux.desktop bulunamadı.')

    icon_dst = icons_dir / 'yaver-linux.svg'
    shutil.copy2(icon_src, icon_dst)
    os.chmod(icon_dst, 0o600)

    # Also write a 512x512 PNG fallback for environments expecting raster hicolor icons
    icon_png_dst = icons_png_dir / 'yaver-linux.png'
    try:
        from PySide6.QtGui import QImage
        from PySide6.QtCore import Qt
        img = QImage(str(icon_src))
        if not img.isNull():
            img.scaled(512, 512, Qt.AspectRatioMode.KeepAspectRatio, Qt.TransformationMode.SmoothTransformation).save(str(icon_png_dst), 'PNG')
            os.chmod(icon_png_dst, 0o600)
    except Exception:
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
