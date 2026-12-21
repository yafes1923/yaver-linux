# SPDX-License-Identifier: GPL-3.0-or-later
"""Kaynak deposundan masaüstü başlatıcısı kurulumu için ince sarmalayıcı.

Asıl uygulama paket içindedir (`yaver_linux.desktop_entry`); böylece wheel/PyPI kurulumları da
`python -m yaver_linux.desktop_entry` ile aynı kurulumu yapar. Onaylı logolar değiştirilmez.
"""
from pathlib import Path
import sys

_SRC = Path(__file__).resolve().parents[1] / "src"
if (_SRC / "yaver_linux").is_dir() and str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))

from yaver_linux import desktop_entry as _impl  # noqa: E402

ROOT = _impl.ROOT
PNG_SIZES = _impl.PNG_SIZES
HIDPI_2X_SIZES = _impl.HIDPI_2X_SIZES
ICON_NAME = _impl.ICON_NAME
ASSET_DIRS = _impl.ASSET_DIRS
asset_path = _impl.asset_path


def install_user_desktop(data_home=None, exec_path=None):
    """Çağıranın bu modülde ezdiği ASSET_DIRS değerini uygular ve sonra eski hâline döndürür."""
    previous = _impl.ASSET_DIRS
    _impl.ASSET_DIRS = ASSET_DIRS
    try:
        return _impl.install_user_desktop(data_home, exec_path)
    finally:
        _impl.ASSET_DIRS = previous


def main() -> int:
    return _impl.main()


if __name__ == "__main__":
    raise SystemExit(main())
