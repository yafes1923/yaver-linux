"""Read-only automatic status and freshness detection for privileged Yaver helpers.

Strictly unprivileged and read-only:
- NEVER elevates, writes system paths, or executes user-writable/model-generated files.
- Verifies root ownership (uid == 0), non-group/world-writable permissions (mode & 0o022 == 0),
  protocol markers inside the installed zipapp, Polkit policy XML digest parity, and embedded
  source-module SHA-256 parity against the current Yaver codebase.
"""
from __future__ import annotations
from ..paths import project_root as _yaver_root

from dataclasses import dataclass
import hashlib
import os
from pathlib import Path
import shutil
import stat
from zipfile import BadZipFile, ZipFile

_REPO_ROOT = _yaver_root()

_MANAGEMENT_SOURCES = {
    "jarvis_management/native_alpm.py": "src/yaver_linux/actions/native_alpm.py",
    "jarvis_management/package_policy.py": "src/yaver_linux/actions/package_policy.py",
    "jarvis_management/privileged_packages.py": "src/yaver_linux/actions/privileged_packages.py",
    "jarvis_management/transaction_log.py": "src/yaver_linux/actions/transaction_log.py",
}

_ADMIN_SOURCES = {
    "jarvis_admin/admin_policy.py": "src/yaver_linux/actions/admin_policy.py",
    "jarvis_admin/privileged_admin.py": "src/yaver_linux/actions/privileged_admin.py",
}


@dataclass(frozen=True)
class HelperStatus:
    name: str
    helper_path: str
    policy_path: str
    installed: bool
    trusted_permissions: bool
    protocol_ok: bool
    policy_matches: bool
    up_to_date: bool
    installed_sha256: str
    changed_modules: tuple[str, ...]
    status_tr: str


def _sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _trusted_root_file(path: Path) -> bool:
    try:
        resolved = path.resolve()
        if not resolved.is_file() or not os.access(resolved, os.R_OK):
            return False
        for node in (resolved, *resolved.parents):
            st = node.stat()
            if st.st_uid != 0 or (st.st_mode & 0o022):
                return False
        return True
    except OSError:
        return False


def inspect_helper(
    name: str,
    *,
    helper_path: Path,
    policy_path: Path,
    expected_policy_src: Path,
    expected_protocol: bytes,
    source_map: dict[str, str],
    repo_root: Path = _REPO_ROOT,
) -> HelperStatus:
    installed = helper_path.is_file() and os.access(helper_path, os.X_OK)
    trusted = _trusted_root_file(helper_path) if installed else False
    installed_sha = ""
    protocol_ok = False
    changed: list[str] = []

    if installed:
        try:
            raw = helper_path.read_bytes()
            installed_sha = _sha256_bytes(raw)
            with ZipFile(helper_path) as zf:
                proto = zf.read("protocol-version") if "protocol-version" in zf.namelist() else b""
                protocol_ok = (proto == expected_protocol)
                if name == "management-helper":
                    protocol_ok = protocol_ok and (
                        "exit-status" in zf.namelist() and zf.read("exit-status") == b"1"
                    )
                for archive_member, rel_src in source_map.items():
                    src_file = repo_root / rel_src
                    if not src_file.is_file():
                        continue
                    expected_bytes = src_file.read_bytes()
                    actual_bytes = zf.read(archive_member) if archive_member in zf.namelist() else b""
                    if actual_bytes != expected_bytes:
                        changed.append(Path(rel_src).name)
        except (OSError, BadZipFile, KeyError):
            protocol_ok = False
            changed.append("archive")

    policy_matches = False
    if policy_path.is_file() and expected_policy_src.is_file() and _trusted_root_file(policy_path):
        try:
            policy_matches = (policy_path.read_bytes() == expected_policy_src.read_bytes())
        except OSError:
            policy_matches = False

    up_to_date = bool(installed and trusted and protocol_ok and policy_matches and not changed)

    if not installed:
        status_tr = f"{name} kurulu değil."
    elif not trusted:
        status_tr = f"{name} güvenli root izinleriyle kurulu değil."
    elif not protocol_ok:
        status_tr = f"{name} protokol sürümü uyumsuz veya eski."
    elif not policy_matches:
        status_tr = f"{name} Polkit politika dosyası güncel değil."
    elif changed:
        status_tr = f"{name} güncel değil ({', '.join(changed)})."
    else:
        status_tr = f"{name} güncel ve doğrulandı."

    return HelperStatus(
        name=name,
        helper_path=str(helper_path),
        policy_path=str(policy_path),
        installed=installed,
        trusted_permissions=trusted,
        protocol_ok=protocol_ok,
        policy_matches=policy_matches,
        up_to_date=up_to_date,
        installed_sha256=installed_sha,
        changed_modules=tuple(changed),
        status_tr=status_tr,
    )


def inspect_all_helpers(
    *,
    repo_root: Path = _REPO_ROOT,
    helper_dir: Path = Path("/usr/lib/yaver-linux"),
    policy_dir: Path = Path("/usr/share/polkit-1/actions"),
) -> dict[str, HelperStatus]:
    """Inspect both privileged Yaver helpers (read-only) and report freshness & trust."""
    return {
        "management-helper": inspect_helper(
            "management-helper",
            helper_path=helper_dir / "management-helper",
            policy_path=policy_dir / "org.yaverlinux.paketler.policy",
            expected_policy_src=repo_root / "packaging" / "org.yaverlinux.paketler.policy",
            expected_protocol=b"2",
            source_map=_MANAGEMENT_SOURCES,
            repo_root=repo_root,
        ),
        "admin-helper": inspect_helper(
            "admin-helper",
            helper_path=helper_dir / "admin-helper",
            policy_path=policy_dir / "org.yaverlinux.yonetim.policy",
            expected_policy_src=repo_root / "packaging" / "org.yaverlinux.yonetim.policy",
            expected_protocol=b"1",
            source_map=_ADMIN_SOURCES,
            repo_root=repo_root,
        ),
    }


HELPERS_ARCH_ONLY_TR = "Bu koruma yalnız Arch tabanlı dağıtımlar için paketleniyor; bu bilgisayara kurulamaz."


def helpers_unavailable_tr() -> str:
    """Why the helper package cannot be installed here; empty where it can."""
    return "" if shutil.which("pacman") else HELPERS_ARCH_ONLY_TR


def helper_lifecycle_summary(*, repo_root: Path = _REPO_ROOT) -> dict:
    """Return a concise UI-safe summary of helper installation & update status."""
    statuses = inspect_all_helpers(repo_root=repo_root)
    outdated = [st for st in statuses.values() if not st.up_to_date]
    unavailable = helpers_unavailable_tr() if not any(st.installed for st in statuses.values()) else ""
    return {
        "all_up_to_date": len(outdated) == 0,
        "unavailable_tr": unavailable,
        "outdated_names": [st.name for st in outdated],
        "summary_tr": (
            "Tüm yetkili sistem yardımcıları güncel ve doğrulandı."
            if not outdated
            else unavailable or "Güncellenmesi veya kurulması gereken yardımcılar: "
            + " · ".join(st.status_tr for st in outdated)
        ),
        "helpers": {
            k: {
                "installed": v.installed,
                "trusted_permissions": v.trusted_permissions,
                "protocol_ok": v.protocol_ok,
                "policy_matches": v.policy_matches,
                "up_to_date": v.up_to_date,
                "changed_modules": list(v.changed_modules),
                "sha256_short": v.installed_sha256[:16],
                "status_tr": v.status_tr,
            }
            for k, v in statuses.items()
        },
    }
