"""Safe, general complete-application-removal discovery, user-scope residual cleanup,
and post-removal artifact verification across pacman and Flatpak.

Security & Data-Preservation Invariants:
- NEVER blindly deletes user directories, personal files (Documents/Desktop/Downloads/etc.),
  shared dependencies, or unrelated pre-existing orphan packages.
- Only identifies dependencies that become unused SPECIFICALLY due to removing the target package.
- Only matches high-confidence application-specific config/cache/data/desktop/user-service
  artifacts derived from package/Flatpak/.desktop metadata; symlinks are never followed.
- All cleanup targets are included in the single removal approval preview (zero extra prompts),
  and remaining artifacts are independently verified after removal.
"""
from __future__ import annotations

import os
from pathlib import Path
import re
import shutil
import subprocess
from typing import Any, Callable

from .package_policy import CRITICAL, assess_package_risk, is_critical_package_name

# Directories inside $HOME that must NEVER be touched by application cleanup.
PROTECTED_HOME_NAMES = frozenset({
    "desktop", "masaüstü", "masaustu",
    "documents", "belgeler",
    "downloads", "indirilenler", "i̇ndirilenler",
    "pictures", "resimler",
    "videos", "videolar",
    "music", "müzik", "muzik",
    "projects", "projeler", "public", "templates", "şablonlar",
    ".ssh", ".gnupg", ".aws", ".kube", ".codex", ".gemini", ".pki",
    "keyrings", "kwalletd", "yaver-linux",
})

# Generic tokens too broad to ever match a directory name safely on their own.
GENERIC_APP_TOKENS = frozenset({
    "app", "gui", "gtk", "qt", "qt5", "qt6", "cli", "bin", "lib", "libs",
    "core", "common", "data", "docs", "doc", "dev", "devel", "base",
    "linux", "gnu", "desktop", "client", "server", "daemon", "service",
    "config", "cache", "share", "local", "user", "system", "runtime",
    "python", "python3", "perl", "ruby", "node", "java", "rust", "go",
    "kde", "plasma", "gnome", "xdg", "freedesktop", "systemd", "dbus",
    "font", "fonts", "icon", "icons", "theme", "themes", "plugin", "plugins",
    "tool", "tools", "util", "utils", "helper", "manager", "settings",
})

_PKG_SUFFIXES = (
    "-gtk-app", "-qt-app", "-desktop-bin", "-appimage", "-bin", "-git",
    "-gtk", "-qt", "-app", "-gui", "-desktop", "-client", "-cli",
)


def _dir_size_bytes(path: Path, *, max_entries: int = 4000) -> int:
    try:
        if path.is_symlink():
            return 0
        if path.is_file():
            return path.stat(follow_symlinks=False).st_size
        if not path.is_dir():
            return 0
        total = 0
        stack = [path]
        seen = 0
        while stack and seen < max_entries:
            cur = stack.pop()
            try:
                for entry in os.scandir(cur):
                    seen += 1
                    try:
                        if entry.is_symlink():
                            continue
                        if entry.is_file(follow_symlinks=False):
                            total += entry.stat(follow_symlinks=False).st_size
                        elif entry.is_dir(follow_symlinks=False):
                            stack.append(Path(entry.path))
                    except OSError:
                        continue
            except OSError:
                continue
        return total
    except OSError:
        return 0


def _derive_app_tokens(
    package: str,
    *,
    provider: str = "pacman",
    app_id: str = "",
    desktop_id: str = "",
    owned_binaries: tuple[str, ...] = (),
    wm_classes: tuple[str, ...] = (),
) -> set[str]:
    """Derive narrow, high-confidence directory/file tokens strictly belonging to the target app."""
    tokens: set[str] = set()
    raw_names: list[str] = [package]
    if app_id:
        raw_names.append(app_id)
        if "." in app_id:
            raw_names.append(app_id.rsplit(".", 1)[-1])
    if desktop_id:
        base_d = desktop_id.removesuffix(".desktop")
        raw_names.append(base_d)
        if "." in base_d:
            raw_names.append(base_d.rsplit(".", 1)[-1])
    raw_names.extend(owned_binaries)
    raw_names.extend(wm_classes)

    for raw in raw_names:
        low = str(raw or "").strip().lower()
        if not low:
            continue
        candidates = {low}
        for suf in _PKG_SUFFIXES:
            if low.endswith(suf) and len(low) - len(suf) >= 4:
                candidates.add(low[: -len(suf)])
        # Compact form without hyphens/underscores (e.g. "proton-vpn" -> "protonvpn")
        for c in list(candidates):
            compact = c.replace("-", "").replace("_", "")
            if len(compact) >= 5:
                candidates.add(compact)
        for c in candidates:
            if len(c) < 4 or c in GENERIC_APP_TOKENS or c in PROTECTED_HOME_NAMES:
                continue
            if re.fullmatch(r"[a-z0-9][a-z0-9._+-]{2,80}", c):
                tokens.add(c)
    return tokens


def _inspect_pacman_owned_metadata(package: str, *, runner: Callable[..., Any] = subprocess.run) -> dict[str, Any]:
    """Read-only inspection of binaries, .desktop StartupWMClass, and systemd units owned by a pacman package."""
    binaries: list[str] = []
    wm_classes: list[str] = []
    system_units: list[str] = []
    user_units: list[str] = []
    if not Path("/usr/bin/pacman").is_file():
        return {"binaries": binaries, "wm_classes": wm_classes, "system_units": system_units, "user_units": user_units}
    try:
        proc = runner(
            ["/usr/bin/pacman", "-Qlq", "--", package],
            capture_output=True, text=True, timeout=5, check=False,
            env={"PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8"},
        )
        if proc.returncode != 0:
            return {"binaries": binaries, "wm_classes": wm_classes, "system_units": system_units, "user_units": user_units}
        for ln in (proc.stdout or "").splitlines():
            p = ln.strip()
            if not p or p.endswith("/"):
                continue
            if p.startswith("/usr/bin/"):
                bname = Path(p).name
                if bname and bname not in binaries:
                    binaries.append(bname)
            elif p.startswith("/usr/share/applications/") and p.endswith(".desktop"):
                try:
                    txt = Path(p).read_text(encoding="utf-8", errors="replace")[:8192]
                    m = re.search(r"(?m)^StartupWMClass\s*=\s*(.+)$", txt)
                    if m and m.group(1).strip():
                        wm_classes.append(m.group(1).strip())
                except OSError:
                    pass
            elif p.startswith("/usr/lib/systemd/system/") and p.endswith((".service", ".timer")):
                system_units.append(Path(p).name)
            elif p.startswith("/usr/lib/systemd/user/") and p.endswith((".service", ".timer")):
                user_units.append(Path(p).name)
    except (OSError, subprocess.SubprocessError):
        pass
    return {
        "binaries": binaries[:12],
        "wm_classes": wm_classes[:8],
        "system_units": system_units[:8],
        "user_units": user_units[:8],
    }


def inspect_pacman_package_metadata(
    package: str,
    *,
    runner: Callable[..., Any] = subprocess.run,
) -> dict[str, Any]:
    """Read-only structured `pacman -Qi` metadata parser (LC_ALL=C.UTF-8)."""
    info: dict[str, Any] = {
        "name": str(package or "").strip(),
        "installed": False,
        "version": "",
        "description": "",
        "url": "",
        "groups": [],
        "provides": [],
        "depends_on": [],
        "required_by": [],
        "optional_for": [],
        "install_reason": "",
        "installed_size_bytes": 0,
    }
    if not info["name"] or not Path("/usr/bin/pacman").is_file():
        return info
    if not re.fullmatch(r"[a-z0-9][a-z0-9@._+\-]{0,79}", info["name"]):
        return info
    try:
        proc = runner(
            ["/usr/bin/pacman", "-Qi", "--", info["name"]],
            capture_output=True, text=True, timeout=5, check=False,
            env={"PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8"},
        )
        if proc.returncode != 0:
            return info
        info["installed"] = True
        current_key = ""
        fields: dict[str, str] = {}
        for ln in (proc.stdout or "").splitlines():
            if ":" in ln and not ln.startswith(" "):
                k, v = ln.split(":", 1)
                current_key = k.strip().lower()
                fields[current_key] = v.strip()
            elif current_key and ln.startswith(" "):
                fields[current_key] = (fields.get(current_key, "") + " " + ln.strip()).strip()

        def _list_field(key: str) -> list[str]:
            val = fields.get(key, "").strip()
            if not val or val.lower() == "none":
                return []
            return [tok for tok in val.split() if tok]

        info["version"] = fields.get("version", "")
        info["description"] = fields.get("description", "")
        info["url"] = fields.get("url", "")
        info["groups"] = _list_field("groups")
        info["provides"] = _list_field("provides")
        info["depends_on"] = _list_field("depends on")
        info["required_by"] = _list_field("required by")
        info["optional_for"] = _list_field("optional for")
        info["install_reason"] = fields.get("install reason", "")
        sz_raw = fields.get("installed size", "")
        m_sz = re.match(r"([0-9]+(?:\.[0-9]+)?)\s*([KMGT]?i?B)", sz_raw, re.IGNORECASE)
        if m_sz:
            num = float(m_sz.group(1))
            unit = m_sz.group(2).lower()
            mult = {"b": 1, "kib": 1024, "kb": 1000, "mib": 1024**2, "mb": 1000**2, "gib": 1024**3, "gb": 1000**3}.get(unit, 1)
            info["installed_size_bytes"] = int(round(num * mult))
    except (OSError, subprocess.SubprocessError):
        pass
    return info


def _extract_family_stems(primary_package: str, query: str = "", url: str = "") -> set[str]:
    """Derive narrow application-family stems for discovering sibling/orphan packages of the same app."""
    stems: set[str] = set()
    raw = str(primary_package or "").strip().lower()
    if raw:
        base = raw
        for suf in _PKG_SUFFIXES + ("-daemon", "-service", "-common", "-core", "-linux", "-data", "-lang"):
            if base.endswith(suf) and len(base) - len(suf) >= 4:
                base = base[: -len(suf)]
        if len(base) >= 4 and base not in GENERIC_APP_TOKENS:
            stems.add(base)
        # First significant prefix segment (e.g. "proton-vpn-daemon" -> "proton-vpn" and "proton")
        parts = [p for p in re.split(r"[-_]+", base) if p and p not in GENERIC_APP_TOKENS]
        if len(parts) >= 2:
            stems.add(f"{parts[0]}-{parts[1]}")
        if parts and len(parts[0]) >= 5 and parts[0] not in GENERIC_APP_TOKENS:
            stems.add(parts[0])
    q_parts = [p for p in re.findall(r"[a-z0-9]+", str(query or "").lower()) if len(p) >= 4 and p not in GENERIC_APP_TOKENS]
    if len(q_parts) >= 2:
        stems.add(f"{q_parts[0]}-{q_parts[1]}")
    if q_parts and len(q_parts[0]) >= 5:
        stems.add(q_parts[0])
    # Upstream project organization/repo segment (e.g. github.com/ProtonVPN/...)
    if url:
        m = re.search(r"https?://(?:www\.)?(?:github\.com|gitlab\.com)/([A-Za-z0-9_.-]+)", url, re.IGNORECASE)
        if m:
            org = m.group(1).lower()
            if len(org) >= 5 and org not in GENERIC_APP_TOKENS:
                stems.add(org)
    return {s for s in stems if len(s) >= 4 and s not in GENERIC_APP_TOKENS and s not in PROTECTED_HOME_NAMES}


def discover_related_installed_packages(
    primary_package: str,
    *,
    query: str = "",
    provider: str = "pacman",
    runner: Callable[..., Any] = subprocess.run,
) -> list[dict[str, Any]]:
    """Discover related installed sibling/component/orphan packages belonging to the same application.

    Preserves shared dependencies, critical system packages, and unrelated orphan packages:
    only includes packages that match the application's narrow family stems or upstream project
    AND have no installed reverse dependencies outside the removal set.
    """
    if provider != "pacman" or not Path("/usr/bin/pacman").is_file():
        return []
    primary = str(primary_package or "").strip()
    if not primary:
        return []
    primary_meta = inspect_pacman_package_metadata(primary, runner=runner)
    stems = _extract_family_stems(primary, query=query, url=primary_meta.get("url", ""))
    if not stems:
        return []
    primary_org = ""
    if primary_meta.get("url"):
        m_org = re.search(r"https?://(?:www\.)?(?:github\.com|gitlab\.com)/([A-Za-z0-9_.-]+)", primary_meta["url"], re.IGNORECASE)
        if m_org:
            primary_org = m_org.group(1).lower()

    try:
        q_all = runner(
            ["/usr/bin/pacman", "-Qq"],
            capture_output=True, text=True, timeout=5, check=False,
            env={"PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8"},
        )
        if q_all.returncode != 0:
            return []
        installed = [ln.strip() for ln in (q_all.stdout or "").splitlines() if ln.strip()]
    except (OSError, subprocess.SubprocessError):
        return []

    orphans: set[str] = set()
    try:
        q_dt = runner(
            ["/usr/bin/pacman", "-Qdtq"],
            capture_output=True, text=True, timeout=4, check=False,
            env={"PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8"},
        )
        if q_dt.returncode == 0:
            orphans = {ln.strip() for ln in (q_dt.stdout or "").splitlines() if ln.strip()}
    except (OSError, subprocess.SubprocessError):
        pass

    # Filter candidate package names by narrow family stem match (word/hyphen bounded)
    candidates: list[str] = []
    for pkg in installed:
        if pkg == primary or is_critical_package_name(pkg):
            continue
        low = pkg.lower()
        seg_tokens = set(re.split(r"[-_]+", low))
        if any(
            low == st or low.startswith(st + "-") or f"-{st}-" in low or low.endswith("-" + st) or st in seg_tokens
            for st in stems
        ):
            candidates.append(pkg)
        if len(candidates) >= 24:
            break

    if not candidates:
        return []

    # Inspect metadata for each candidate and iteratively prune any package required by
    # an installed package OUTSIDE the candidate removal set (strict shared-dependency protection!).
    meta_by_pkg: dict[str, dict[str, Any]] = {}
    for cand in candidates:
        cm = inspect_pacman_package_metadata(cand, runner=runner)
        if not cm.get("installed"):
            continue
        risk = assess_package_risk(cand, operation="remove", metadata=cm, required_by=cm.get("required_by", ()))
        if risk["blocked"] or risk["critical_system"] or risk["secret_service_provider"]:
            continue
        # Confirm genuine family affinity: either shares upstream org, or shares multi-token stem, or is an orphan matching primary stem
        cand_url = str(cm.get("url") or "").lower()
        same_org = bool(primary_org and f"/{primary_org}/" in cand_url)
        strong_stem = any(len(st) >= 5 and ("-" in st or st in cand_url or cand in orphans) and (st in cand.lower()) for st in stems)
        if same_org or strong_stem:
            meta_by_pkg[cand] = cm

    # Fixed-point pruning: keep only candidates whose Required By is empty or strictly inside `{primary} | kept`.
    kept = set(meta_by_pkg.keys())
    changed = True
    while changed:
        changed = False
        allowed_dependents = kept | {primary}
        for cand in list(kept):
            req_by = set(meta_by_pkg[cand].get("required_by") or ())
            if req_by - allowed_dependents:
                kept.discard(cand)
                changed = True

    return [
        {
            "name": name,
            "version": meta_by_pkg[name].get("version", ""),
            "is_orphan": name in orphans,
            "url": meta_by_pkg[name].get("url", ""),
            "installed_size_bytes": meta_by_pkg[name].get("installed_size_bytes", 0),
        }
        for name in sorted(kept)
    ]


def compute_target_unused_deps(
    package: str | list[str] | tuple[str, ...],
    *,
    provider: str = "pacman",
    runner: Callable[..., Any] = subprocess.run,
) -> list[dict[str, str]]:
    """Compute dependencies that become unused SOLELY because `package` (or target package set) is removed.

    Uses read-only `pacman -Rs --print-format` (never mutates DB or removes unrelated orphans).
    Excludes CRITICAL system packages so shared/core infrastructure is always preserved.
    """
    if provider != "pacman" or not Path("/usr/bin/pacman").is_file():
        return []
    targets = [package] if isinstance(package, str) else list(package or ())
    clean_targets = [str(p).strip() for p in targets if re.fullmatch(r"[a-z0-9][a-z0-9@._+\-]{0,79}", str(p or "").strip())]
    if not clean_targets:
        return []
    target_set = set(clean_targets)
    try:
        proc = runner(
            ["/usr/bin/pacman", "-Rs", "--print-format", "%n|%v", "--", *clean_targets],
            capture_output=True, text=True, timeout=6, check=False,
            env={"PATH": "/usr/bin:/bin", "LC_ALL": "C.UTF-8"},
        )
        if proc.returncode != 0:
            return []
        deps: list[dict[str, str]] = []
        for ln in (proc.stdout or "").splitlines():
            s = ln.strip()
            if "|" not in s:
                continue
            name, ver = s.split("|", 1)
            name = name.strip()
            if not name or name in target_set:
                continue
            if is_critical_package_name(name):
                continue
            deps.append({"name": name, "version": ver.strip()})
        return deps
    except (OSError, subprocess.SubprocessError):
        return []


def _is_safe_child(path: Path, home: Path) -> bool:
    try:
        if path.is_symlink():
            return False
        resolved_home = home.resolve()
        resolved_parent = path.parent.resolve()
        if not (resolved_parent == resolved_home or resolved_home in resolved_parent.parents):
            return False
        for part in path.relative_to(home).parts:
            if part.casefold() in PROTECTED_HOME_NAMES:
                return False
        return True
    except (OSError, ValueError):
        return False


def discover_app_residuals(
    package: str,
    *,
    provider: str = "pacman",
    app_id: str = "",
    desktop_id: str = "",
    extra_packages: tuple[str, ...] | list[str] = (),
    home: Path | None = None,
    runner: Callable[..., Any] = subprocess.run,
) -> dict[str, Any]:
    """Identify application-specific user config, cache, data, desktop entries, and user services."""
    user_home = Path(home) if home else Path.home()
    all_pkgs = [package] + [p for p in (extra_packages or ()) if p and p != package]
    owned: dict[str, list[str]] = {"binaries": [], "wm_classes": [], "system_units": [], "user_units": []}
    if provider == "pacman":
        for pkg_item in all_pkgs[:16]:
            om = _inspect_pacman_owned_metadata(pkg_item, runner=runner)
            for k in ("binaries", "wm_classes", "system_units", "user_units"):
                for v in om.get(k, ()):
                    if v not in owned[k]:
                        owned[k].append(v)
    tokens: set[str] = set()
    for pkg_item in all_pkgs[:16]:
        tokens |= _derive_app_tokens(
            pkg_item,
            provider=provider,
            app_id=app_id,
            desktop_id=desktop_id,
            owned_binaries=tuple(owned["binaries"]),
            wm_classes=tuple(owned["wm_classes"]),
        )

    config_paths: list[dict[str, Any]] = []
    cache_paths: list[dict[str, Any]] = []
    data_paths: list[dict[str, Any]] = []
    desktop_entries: list[dict[str, Any]] = []
    user_services: list[dict[str, Any]] = []
    seen_paths: set[str] = set()

    def _scan_exact_dir(base_dir: Path, bucket: list[dict[str, Any]], kind: str) -> None:
        if not base_dir.is_dir() or base_dir.is_symlink():
            return
        try:
            for entry in os.scandir(base_dir):
                p = Path(entry.path)
                if entry.is_symlink() or not _is_safe_child(p, user_home):
                    continue
                low = entry.name.casefold()
                compact = low.replace("-", "").replace("_", "").replace(" ", "")
                if low in tokens or compact in tokens:
                    key = str(p)
                    if key not in seen_paths:
                        seen_paths.add(key)
                        bucket.append({"path": key, "kind": kind, "bytes": _dir_size_bytes(p)})
        except OSError:
            pass

    _scan_exact_dir(user_home / ".config", config_paths, "config")
    _scan_exact_dir(user_home / ".cache", cache_paths, "cache")
    _scan_exact_dir(user_home / ".local" / "share", data_paths, "data")

    # Flatpak exact per-app sandbox directory (~/.var/app/<app_id>)
    if provider == "flatpak" and app_id and "." in app_id:
        fp_dir = user_home / ".var" / "app" / app_id
        if fp_dir.exists() and not fp_dir.is_symlink() and _is_safe_child(fp_dir, user_home):
            key = str(fp_dir)
            if key not in seen_paths:
                seen_paths.add(key)
                data_paths.append({"path": key, "kind": "flatpak_data", "bytes": _dir_size_bytes(fp_dir)})

    # User-override .desktop entries and autostart entries matching Exec/StartupWMClass
    exec_probes = {b.casefold() for b in owned["binaries"] if len(b) >= 4} | tokens
    for ddir, kind in (
        (user_home / ".local" / "share" / "applications", "desktop_entry"),
        (user_home / ".config" / "autostart", "autostart"),
    ):
        if not ddir.is_dir() or ddir.is_symlink():
            continue
        try:
            for entry in os.scandir(ddir):
                if not entry.name.endswith(".desktop") or entry.is_symlink():
                    continue
                p = Path(entry.path)
                if not _is_safe_child(p, user_home):
                    continue
                stem = p.stem.casefold()
                matched = stem in tokens or (app_id and stem == app_id.casefold())
                if not matched:
                    try:
                        txt = p.read_text(encoding="utf-8", errors="replace")[:4096]
                        exec_m = re.search(r"(?m)^Exec\s*=\s*(\S+)", txt)
                        if exec_m:
                            exe_name = Path(exec_m.group(1).strip('"\'')).name.casefold()
                            if exe_name in exec_probes:
                                matched = True
                    except OSError:
                        pass
                if matched and str(p) not in seen_paths:
                    seen_paths.add(str(p))
                    desktop_entries.append({"path": str(p), "kind": kind, "bytes": _dir_size_bytes(p)})
        except OSError:
            pass

    # User systemd service/timer files matching the removed app
    user_unit_dir = user_home / ".config" / "systemd" / "user"
    if user_unit_dir.is_dir() and not user_unit_dir.is_symlink():
        owned_user_unit_names = {u.casefold() for u in owned["user_units"]}
        try:
            for entry in os.scandir(user_unit_dir):
                if not entry.name.endswith((".service", ".timer")) or entry.is_symlink():
                    continue
                p = Path(entry.path)
                if not _is_safe_child(p, user_home):
                    continue
                stem = p.stem.casefold()
                matched = entry.name.casefold() in owned_user_unit_names or stem in tokens
                if matched and str(p) not in seen_paths:
                    seen_paths.add(str(p))
                    user_services.append({"path": str(p), "unit": entry.name, "kind": "user_service", "bytes": _dir_size_bytes(p)})
        except OSError:
            pass

    all_items = config_paths + cache_paths + data_paths + desktop_entries + user_services
    total_bytes = sum(int(it.get("bytes", 0) or 0) for it in all_items)
    return {
        "package": package,
        "provider": provider,
        "config_paths": config_paths,
        "cache_paths": cache_paths,
        "data_paths": data_paths,
        "desktop_entries": desktop_entries,
        "user_services": user_services,
        "system_units_owned": owned["system_units"],
        "total_items": len(all_items),
        "total_bytes": total_bytes,
        "protected_note": "Paylaşılan bağımlılıklar, ilgisiz yetim paketler ve kişisel belgeler (Masaüstü/Belgeler/İndirilenler vb.) korunur.",
    }


def execute_approved_residual_cleanup(
    residuals: dict[str, Any] | None,
    *,
    home: Path | None = None,
    runner: Callable[..., Any] = subprocess.run,
) -> dict[str, Any]:
    """Clean ONLY the exact approved user-scope app residuals after package removal succeeds."""
    if not isinstance(residuals, dict) or not residuals.get("total_items"):
        return {"ok": True, "cleaned": [], "failed": [], "freed_bytes": 0, "remaining": []}

    user_home = Path(home) if home else Path.home()
    cleaned: list[str] = []
    failed: list[dict[str, str]] = []
    freed_bytes = 0

    # 1. Disable/stop matched user systemd units before removing unit files
    for svc in residuals.get("user_services") or ():
        unit = str(svc.get("unit") or "").strip()
        if unit and re.fullmatch(r"[A-Za-z0-9@._-]+\.(?:service|timer)", unit):
            try:
                runner(
                    ["/usr/bin/systemctl", "--user", "disable", "--now", unit],
                    capture_output=True, text=True, timeout=6, check=False,
                )
            except (OSError, subprocess.SubprocessError):
                pass

    # 2. Remove exact previewed & approved user-scope paths (never follow symlinks, never touch protected dirs)
    all_entries = (
        list(residuals.get("user_services") or ())
        + list(residuals.get("desktop_entries") or ())
        + list(residuals.get("cache_paths") or ())
        + list(residuals.get("config_paths") or ())
        + list(residuals.get("data_paths") or ())
    )
    for item in all_entries:
        raw_p = str(item.get("path") or "").strip()
        if not raw_p:
            continue
        p = Path(raw_p)
        if not p.exists() and not p.is_symlink():
            continue
        if not _is_safe_child(p, user_home):
            failed.append({"path": raw_p, "reason": "güvenlik sınırı nedeniyle atlandı"})
            continue
        try:
            sz = int(item.get("bytes") or 0) or _dir_size_bytes(p)
            if p.is_dir():
                shutil.rmtree(p)
            else:
                p.unlink()
            if not p.exists():
                cleaned.append(raw_p)
                freed_bytes += sz
            else:
                failed.append({"path": raw_p, "reason": "silme sonrası hâlâ mevcut"})
        except OSError as exc:
            failed.append({"path": raw_p, "reason": str(exc)[:120]})

    # 3. Reload user systemd daemon if any user unit was cleaned
    if any(str(c).endswith((".service", ".timer")) for c in cleaned):
        try:
            runner(["/usr/bin/systemctl", "--user", "daemon-reload"], capture_output=True, text=True, timeout=5, check=False)
        except (OSError, subprocess.SubprocessError):
            pass

    # 4. Independent post-cleanup verification
    remaining = [str(it.get("path")) for it in all_entries if it.get("path") and Path(str(it["path"])).exists()]
    return {
        "ok": len(failed) == 0 and len(remaining) == 0,
        "cleaned": cleaned,
        "failed": failed,
        "freed_bytes": freed_bytes,
        "remaining": remaining,
    }


def verify_post_removal(
    package: str,
    *,
    provider: str = "pacman",
    extra_packages: tuple[str, ...] | list[str] = (),
    residuals: dict[str, Any] | None = None,
    unused_deps: list[dict[str, str]] | None = None,
    runner: Callable[..., Any] = subprocess.run,
) -> dict[str, Any]:
    """Independently verify target package(s) absence, unused-dep state, and residual path absence."""
    all_targets = [package] + [p for p in (extra_packages or ()) if p and p != package]
    remaining_targets: list[str] = []
    remaining_deps: list[str] = []
    if provider == "pacman" and Path("/usr/bin/pacman").is_file():
        for tgt in all_targets:
            q = runner(["/usr/bin/pacman", "-Q", "--", tgt], capture_output=True, text=True, timeout=4, check=False)
            if q.returncode == 0:
                remaining_targets.append(tgt)
        for dep in (unused_deps or ()):
            dname = str(dep.get("name") or "")
            if dname:
                dq = runner(["/usr/bin/pacman", "-Q", "--", dname], capture_output=True, text=True, timeout=3, check=False)
                if dq.returncode == 0:
                    remaining_deps.append(dname)
    elif provider == "flatpak" and Path("/usr/bin/flatpak").is_file():
        fq = runner(["/usr/bin/flatpak", "info", package], capture_output=True, text=True, timeout=4, check=False)
        if fq.returncode == 0:
            remaining_targets.append(package)
    still_installed = bool(remaining_targets)

    remaining_paths: list[str] = []
    if isinstance(residuals, dict):
        for key in ("config_paths", "cache_paths", "data_paths", "desktop_entries", "user_services"):
            for it in (residuals.get(key) or ()):
                rp = str(it.get("path") or "")
                if rp and Path(rp).exists():
                    remaining_paths.append(rp)

    return {
        "package_removed": not still_installed,
        "remaining_targets": remaining_targets,
        "remaining_unused_deps": remaining_deps,
        "remaining_user_paths": remaining_paths,
        "fully_clean": (not still_installed) and (not remaining_deps) and (not remaining_paths),
    }
