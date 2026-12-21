"""Yaver Linux kurulum kökü çözümleyicisi.

İki kurulum biçimi desteklenir:

* **Kaynak deposu** (``./kur.sh``): paket ``<depo>/src/yaver_linux`` altındadır;
  kök depo dizinidir, kişisel veriler ``<depo>/.runtime`` içinde kalır (mevcut
  kullanıcıların verisi taşınmaz).
* **Wheel / PyPI / sistem paketi**: paket ``site-packages`` altındadır; kök
  ``$XDG_DATA_HOME/yaver-linux`` olur, veriler ``.../yaver-linux/.runtime``
  içinde tutulur ve sanal ortam yeniden kurulunca kaybolmaz.

``YAVER_HOME`` ortam değişkeni kökü açıkça belirler (yalıtılmış testler).
"""
from __future__ import annotations

import os
import shlex
import sys
from pathlib import Path

PACKAGE_DIR = Path(__file__).resolve().parent


def source_root() -> Path | None:
    """Paket bir kaynak deposundan çalışıyorsa depo kökü, değilse ``None``."""
    root = PACKAGE_DIR.parents[1]
    if PACKAGE_DIR.parent.name == "src" and (root / "pyproject.toml").is_file():
        return root
    return None


def installed_home() -> Path:
    base = os.environ.get("XDG_DATA_HOME") or str(Path.home() / ".local" / "share")
    return Path(base).expanduser() / "yaver-linux"


def project_root() -> Path:
    env = os.environ.get("YAVER_HOME", "").strip()
    if env:
        return Path(env).expanduser().resolve()
    return source_root() or installed_home()


def is_source_checkout() -> bool:
    return not os.environ.get("YAVER_HOME", "").strip() and source_root() is not None


def asset_path(name: str) -> Path:
    """Onaylı logo ve görseller: önce paket içi kopya, sonra depo ``assets/``."""
    packaged = PACKAGE_DIR / "assets" / name
    if packaged.is_file():
        return packaged
    src = source_root()
    if src is not None and (src / "assets" / name).is_file():
        return src / "assets" / name
    return packaged


def launcher_text(python: str | None = None) -> str:
    py = shlex.quote(python or sys.executable)
    return (
        "#!/bin/sh\n"
        "# Yaver Linux başlatıcısı (wheel kurulumu; otomatik oluşturuldu)\n"
        "export MALLOC_ARENA_MAX=\"${MALLOC_ARENA_MAX:-2}\"\n"
        f"exec {py} -m yaver_linux \"$@\"\n"
    )


def ensure_installed_layout(root: Path | None = None) -> Path:
    """Wheel kurulumunda kökü ve servislerin çağırdığı ``<kök>/yaver`` başlatıcısını hazırlar.

    Kaynak deposunda hiçbir şey yazmaz (depodaki ``yaver`` betiği kullanılır).
    """
    root = root or project_root()
    if root == source_root():
        return root
    root.mkdir(parents=True, exist_ok=True, mode=0o700)
    launcher = root / "yaver"
    text = launcher_text()
    try:
        current = launcher.read_text(encoding="utf-8") if launcher.is_file() else ""
    except OSError:
        current = ""
    if current != text and not launcher.is_symlink():
        tmp = root / ".yaver.tmp"
        tmp.write_text(text, encoding="utf-8")
        os.chmod(tmp, 0o755)
        os.replace(tmp, launcher)
    return root
