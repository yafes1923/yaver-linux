"""Unprivileged side of the root-owned setup helper: nothing user-writable is ever handed to pkexec to run."""
from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
from typing import Any

from .native_alpm import PackageError, trusted_system_path

SETUP_HELPER = Path("/usr/lib/yaver-linux/setup-helper")
PKEXEC = "/usr/bin/pkexec"


class AuthorizationDeclined(ValueError):
    pass


def setup_helper_problem_tr(helper: Path | None = None) -> str:
    """Why the privileged step cannot run; empty when the fixed helper is present and only root can change it."""
    path = helper or SETUP_HELPER
    if not path.is_file() or not os.access(path, os.X_OK):
        return (f"Yetkili kurulum yardımcısı kurulu değil ({path}). Güvenlik gereği kullanıcı dosyaları yönetici yetkisiyle "
                "çalıştırılmaz; hiçbir değişiklik yapılmadı. Önce güncel imzalı `yaver-linux-helpers` paketini kurun "
                "(adımlar: docs/YETKILI_YARDIMCILAR.md).")
    try:
        trusted_system_path(str(path))
    except (OSError, PackageError):
        return "Yetkili kurulum yardımcısı yalnız root'un değiştirebildiği bir konumda değil; işlem açılmadı."
    return ""


def run_setup_helper(operation: str, payload: dict[str, Any] | None = None, *, timeout: int = 600) -> str:
    problem = setup_helper_problem_tr()
    if problem:
        raise ValueError(problem)
    r = subprocess.run([PKEXEC, str(SETUP_HELPER), operation], input=json.dumps(payload or {}, ensure_ascii=False),
                       capture_output=True, text=True, timeout=timeout, check=False)
    if r.returncode in (126, 127):
        raise AuthorizationDeclined("Polkit yetkilendirmesi verilmedi veya iptal edildi; değişiklik yapılmadı.")
    if r.returncode != 0:
        tail = (r.stderr.strip() or r.stdout.strip()).splitlines()[-1:] or ["bilinmeyen hata"]
        raise ValueError(f"Yetkili işlem tamamlanamadı: {tail[0][:200]}")
    return (r.stdout.strip().splitlines() or [""])[-1]
