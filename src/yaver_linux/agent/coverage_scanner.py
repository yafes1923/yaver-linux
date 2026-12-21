# SPDX-License-Identifier: GPL-3.0-or-later
"""Yaver Linux Muhafız — Hafif ve sıfır-servisli genişletilmiş güvenlik kapsam denetleyicisi.

Tasarım ilkeleri:
- Yeni arka plan servisi, yeni pip paketi veya yapay zekâ çağrısı GEREKTİRMEZ.
- Yalnızca standart Python kütüphanesini kullanır (düşük RAM/CPU).
- Mevcut `guardian_daemon` günlük bakım döngüsüne veya manuel taramaya bağlanabilir.
- Doğrulanamayan hiçbir bileşeni 'güvenli' veya 'kesin tehlikeli' ilan etmez (`unverified`).
- Bilinmeyen kullanıcı ikililerini ASLA çalıştırmaz (yalnızca dosya/sürüm metaverisi okur).
"""
from __future__ import annotations
from ..paths import project_root as _yaver_root

import importlib.metadata as md
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import time
from typing import Any, Callable
import urllib.error
import urllib.parse
import urllib.request

STATUS_LABELS_TR = {
    "audited": "Denetlendi (bilinen açık yok)",
    "affected": "Açık güvenlik kaydı bulundu",
    "outdated_unknown": "Daha yeni sürüm var (güvenlik kaydı doğrulanamadı)",
    "unverified": "Doğrulanamadı (güvenli ilan edilmez)",
    "not_installed": "Kurulu değil",
}

_ALLOWED_HOSTS = frozenset({"api.osv.dev", "api.github.com"})
_MAX_BYTES = 4 * 1024 * 1024
_APPIMAGE_DIRS = ("Applications", ".local/bin", "Downloads", "İndirilenler", "Desktop", "Masaüstü")
_NON_LINUX_OS_TOKENS = frozenset({"windows", "android", "mac", "macos", "ios", "chromeos"})
_GIT_SHA_RE = re.compile(r"^[0-9a-f]{40}$", re.I)
_HOME_PATH_RE = re.compile(r"/home/[^/\s\"'<>]+")


def _mask_home_path(text: str) -> str:
    raw = str(text or "")
    home = str(Path.home())
    if home and home in raw:
        raw = raw.replace(home, "~")
    return _HOME_PATH_RE.sub("~", raw)


class _SameHostRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if urllib.parse.urlsplit(newurl)[:2] != urllib.parse.urlsplit(req.full_url)[:2]:
            raise ValueError("Güvenlik kaynağı başka bir sunucuya yönlendirdi; reddedildi.")
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _fetch_json(url: str, body: Any = None, *, timeout_s: float = 15.0) -> Any:
    parts = urllib.parse.urlsplit(url)
    if parts.scheme != "https" or parts.hostname not in _ALLOWED_HOSTS or parts.username or parts.password:
        raise ValueError("İzin verilmeyen güvenlik kaynağı.")
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"User-Agent": "YaverLinux-Guardian/1.0 (+coverage-audit)", "Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(url, data=data, headers=headers)
    with urllib.request.build_opener(_SameHostRedirect()).open(req, timeout=timeout_s) as resp:
        raw = resp.read(_MAX_BYTES + 1)
    if len(raw) > _MAX_BYTES:
        raise ValueError("Güvenlik kaynağı yanıtı sınırı aştı.")
    return json.loads(raw.decode("utf-8"))


def _parse_ver_tuple(ver: str) -> tuple[int, ...] | None:
    clean = str(ver or "").strip().lstrip("vV")
    clean = re.sub(r"^(?:rust-v|release-)", "", clean, flags=re.I)
    m = re.match(r"^(\d+(?:\.\d+)+)", clean)
    return tuple(int(x) for x in m.group(1).split(".")) if m else None


def _is_newer_version(candidate: str, current: str) -> bool:
    c_t = _parse_ver_tuple(candidate)
    cur_t = _parse_ver_tuple(current)
    if c_t is None or cur_t is None:
        return False
    size = max(len(c_t), len(cur_t))
    return (c_t + (0,) * (size - len(c_t))) > (cur_t + (0,) * (size - len(cur_t)))


# ---------------------------------------------------------------------------
# 1. Python / Yaver .venv bağımlılıkları (OSV PyPI batch + pozitif kontrol + sayfalama)
# ---------------------------------------------------------------------------
def _extract_osv_vuln_detail(vid: str, detail: Any) -> dict[str, Any]:
    """Extract safe, structured OSV vulnerability detail distinguishing real semver fixes from git commits."""
    if not isinstance(detail, dict):
        return {
            "id": vid,
            "cve_aliases": [],
            "severity": "",
            "summary": "",
            "fixed_version": "",
            "fix_available": False,
            "upstream_fix_commit": "",
        }
    aliases = [str(a).strip() for a in (detail.get("aliases") or ()) if str(a).strip()]
    cve_aliases = [a for a in aliases if a.upper().startswith("CVE-")]
    if not cve_aliases and aliases:
        cve_aliases = aliases[:4]

    severity = ""
    db_spec = detail.get("database_specific")
    if isinstance(db_spec, dict) and db_spec.get("severity"):
        severity = str(db_spec["severity"]).strip()
    if not severity:
        sev_list = detail.get("severity")
        if isinstance(sev_list, list):
            for entry in sev_list:
                if isinstance(entry, dict) and entry.get("score"):
                    severity = str(entry["score"]).strip()
                    break

    summary = str(detail.get("summary") or "").strip()
    if not summary:
        details_txt = " ".join(str(detail.get("details") or "").split())
        summary = details_txt[:220] + ("…" if len(details_txt) > 220 else "")
    else:
        summary = " ".join(summary.split())[:220]

    fixed_versions: list[str] = []
    fix_commits: list[str] = []
    for aff in detail.get("affected") or ():
        if not isinstance(aff, dict):
            continue
        for rng in aff.get("ranges") or ():
            if not isinstance(rng, dict):
                continue
            rtype = str(rng.get("type") or "").upper()
            for ev in rng.get("events") or ():
                if not isinstance(ev, dict) or not ev.get("fixed"):
                    continue
                fx = str(ev["fixed"]).strip()
                if not fx:
                    continue
                if rtype == "GIT" or _GIT_SHA_RE.match(fx):
                    if fx not in fix_commits:
                        fix_commits.append(fx)
                else:
                    if fx not in fixed_versions:
                        fixed_versions.append(fx)

    fixed_ver = fixed_versions[0] if fixed_versions else ""
    fix_commit = fix_commits[0] if fix_commits else ""
    return {
        "id": vid,
        "cve_aliases": cve_aliases[:6],
        "severity": severity,
        "summary": summary,
        "fixed_version": fixed_ver,
        "fix_available": bool(fixed_ver),
        "upstream_fix_commit": fix_commit,
    }


def _resolve_pacman_owner(
    pkg_name: str,
    dist_path: str = "",
    *,
    run_fn: Callable[..., Any] = subprocess.run,
    which_fn: Callable[[str], str | None] = shutil.which,
) -> dict[str, str]:
    """Read-only `pacman -Qo` lookup for system-site-packages Python distributions."""
    if not which_fn("pacman"):
        return {"pacman_package": "", "pacman_version": ""}
    candidates: list[str] = []
    if dist_path:
        candidates.append(dist_path)
    if not candidates:
        py_glob = sorted(Path("/usr/lib").glob(f"python3.*/site-packages/{pkg_name}"))
        candidates.extend(str(p) for p in py_glob[:2])
    env = {**os.environ, "LC_ALL": "C"}
    for cand in candidates:
        if not cand:
            continue
        try:
            r = run_fn(
                ["pacman", "-Qo", cand],
                capture_output=True, text=True, timeout=4.0, env=env, check=False,
            )
            out = str(getattr(r, "stdout", "") or "").strip()
            if getattr(r, "returncode", 1) == 0 and out:
                m = re.search(r"\bis owned by\s+(\S+)\s+(\S+)", out)
                if m:
                    return {"pacman_package": m.group(1), "pacman_version": m.group(2)}
        except Exception:
            continue
    return {"pacman_package": "", "pacman_version": ""}


def _python_remediation_tr(
    *,
    name: str,
    managed_by: str,
    pacman_package: str,
    fixed_version: str,
    fix_available: bool,
    upstream_fix_commit: str,
) -> str:
    pkg_label = pacman_package or name
    if managed_by == "pacman":
        if fix_available and fixed_version:
            return (
                f"`{name}` sistem paket yöneticisi (`{pkg_label}`) ile kuruludur; `pip` ile üzerine yazmayın. "
                f"Onaylı tam sistem güncellemesiyle `{pkg_label}` paketini {fixed_version} veya üstüne yükseltin."
            )
        commit_note = f" (üst kaynakta git düzeltme kaydı var: {upstream_fix_commit[:12]}, ancak kararlı sürüm etiketi yok)" if upstream_fix_commit else ""
        return (
            f"`{name}` sistem paket yöneticisi (`{pkg_label}`) ile kuruludur; `pip` ile değiştirmeyin. "
            f"Henüz kararlı PyPI/pacman düzeltme sürümü yayınlanmadı{commit_note}; Arch/CachyOS güvenlik güncellemesini bekleyin."
        )
    if fix_available and fixed_version:
        return f"`{name}` sanal ortam (`venv`) paketini {fixed_version} veya üstüne güncelleyin."
    commit_note = f" (üst kaynak git düzeltmesi: {upstream_fix_commit[:12]})" if upstream_fix_commit else ""
    return f"`{name}` için henüz kararlı PyPI düzeltme sürümü yayınlanmadı{commit_note}; üst kaynak sürümünü bekleyin."


def audit_python_dependencies(
    *,
    packages: dict[str, tuple[str, str]] | None = None,
    package_paths: dict[str, str] | None = None,
    fetch_fn: Callable[..., Any] = _fetch_json,
    detail_fetch_fn: Callable[[str], Any] | None = None,
    run_fn: Callable[..., Any] = subprocess.run,
    which_fn: Callable[[str], str | None] = shutil.which,
    allow_network: bool = True,
) -> dict[str, Any]:
    """`packages`: `{ad: (sürüm, kaynak_katmani)}` ('venv' | 'system-site-packages')."""
    discovered_paths: dict[str, str] = dict(package_paths or {})
    if packages is None:
        packages = {}
        for dist in md.distributions():
            name = (dist.metadata.get("Name") or "").strip()
            if not name or name.lower() == "yaver-linux":
                continue
            loc = str(getattr(dist, "_path", ""))
            origin = "system-site-packages" if loc.startswith("/usr/") else "venv"
            key = name.lower()
            if key not in packages or origin == "venv":
                packages[key] = (dist.version, origin)
                discovered_paths[key] = loc
    if not packages:
        return {
            "category": "python_deps", "status": "unverified",
            "total_count": 0, "clean_count": 0, "affected_count": 0,
            "items": [], "note_tr": "Python paketi okunamadı.",
        }
    if not allow_network:
        return {
            "category": "python_deps", "status": "unverified", "checked_count": 0,
            "total_count": len(packages), "clean_count": 0, "affected_count": 0,
            "items": [], "note_tr": "Çevrimdışı modda PyPI OSV sorgulanmadı.",
        }

    names = sorted(packages)
    queries = [{"package": {"ecosystem": "PyPI", "name": n}, "version": packages[n][0]} for n in names]
    ctrl_idx = len(queries)
    queries.append({"package": {"ecosystem": "PyPI", "name": "requests"}, "version": "2.25.0"})
    try:
        found: dict[int, set[str]] = {i: set() for i in range(len(queries))}
        pending: dict[int, str] = {i: "" for i in range(len(queries))}
        for _ in range(10):
            if not pending:
                break
            order = list(pending)
            batch_q = [
                {**queries[i], **({"page_token": pending[i]} if pending[i] else {})}
                for i in order
            ]
            reply = fetch_fn("https://api.osv.dev/v1/querybatch", {"queries": batch_q})
            rows = reply.get("results") or []
            if len(rows) != len(order):
                raise ValueError("OSV PyPI toplu yanıtı eksik döndü.")
            for idx, row in zip(order, rows):
                for v in (row or {}).get("vulns") or ():
                    if isinstance(v, dict) and v.get("id"):
                        found[idx].add(str(v["id"]))
                tok = str((row or {}).get("next_page_token") or "")
                if idx == ctrl_idx or not tok:
                    pending.pop(idx, None)
                else:
                    pending[idx] = tok
        if pending:
            return {
                "category": "python_deps", "status": "unverified",
                "total_count": len(names), "clean_count": 0, "affected_count": 0,
                "items": [], "note_tr": "OSV PyPI sayfalama tamamlanamadı; boş sonuç güvenli sayılmadı.",
            }
        if not found[ctrl_idx]:
            return {
                "category": "python_deps", "status": "unverified",
                "total_count": len(names), "clean_count": 0, "affected_count": 0,
                "items": [], "note_tr": "OSV PyPI pozitif kontrol başarısız; sonuç güvenli sayılmadı.",
            }
    except Exception as exc:
        return {
            "category": "python_deps", "status": "unverified",
            "total_count": len(names), "clean_count": 0, "affected_count": 0,
            "items": [], "note_tr": f"OSV PyPI sorgulanamadı: {exc}",
        }

    def _fetch_vuln_detail(vid: str) -> Any:
        if detail_fetch_fn is not None:
            return detail_fetch_fn(vid)
        url = f"https://api.osv.dev/v1/vulns/{urllib.parse.quote(vid, safe='')}"
        try:
            return fetch_fn(url, timeout_s=8.0)
        except TypeError:
            return fetch_fn(url)

    detail_budget = 20
    affected = []
    for i, name in enumerate(names):
        if not found[i]:
            continue
        ver, origin = packages[name]
        issue_ids = sorted(found[i])
        issue_details: list[dict[str, Any]] = []
        for vid in issue_ids:
            if detail_budget > 0:
                detail_budget -= 1
                try:
                    raw_det = _fetch_vuln_detail(vid)
                except Exception:
                    raw_det = None
            else:
                raw_det = None
            issue_details.append(_extract_osv_vuln_detail(vid, raw_det))

        all_cves: list[str] = []
        severities: list[str] = []
        fixed_versions: list[str] = []
        fix_commits: list[str] = []
        summaries: list[str] = []
        for det in issue_details:
            for a in det.get("cve_aliases") or ():
                if a not in all_cves:
                    all_cves.append(a)
            if det.get("severity") and det["severity"] not in severities:
                severities.append(det["severity"])
            if det.get("fixed_version") and det["fixed_version"] not in fixed_versions:
                fixed_versions.append(det["fixed_version"])
            if det.get("upstream_fix_commit") and det["upstream_fix_commit"] not in fix_commits:
                fix_commits.append(det["upstream_fix_commit"])
            if det.get("summary") and det["summary"] not in summaries:
                summaries.append(det["summary"])

        dist_path = str(discovered_paths.get(name) or "")
        pac_info = (
            _resolve_pacman_owner(name, dist_path, run_fn=run_fn, which_fn=which_fn)
            if origin == "system-site-packages" else {"pacman_package": "", "pacman_version": ""}
        )
        pacman_pkg = pac_info.get("pacman_package") or ""
        managed_by = "pacman" if (origin == "system-site-packages" and (pacman_pkg or bool(which_fn("pacman")))) else (
            "venv" if origin == "venv" else "system"
        )
        fixed_version = fixed_versions[0] if fixed_versions else ""
        fix_available = bool(fixed_versions) and len(fixed_versions) >= len(issue_details)
        if not fix_available and fixed_versions:
            # Partial fix across multiple advisories: mark fix_available True only if a real semver fix exists for at least one
            fix_available = True
        upstream_fix_commit = fix_commits[0] if fix_commits else ""
        remediation_tr = _python_remediation_tr(
            name=name,
            managed_by=managed_by,
            pacman_package=pacman_pkg,
            fixed_version=fixed_version,
            fix_available=fix_available,
            upstream_fix_commit=upstream_fix_commit,
        )
        affected.append({
            "name": name,
            "version": ver,
            "origin": origin,
            "managed_by": managed_by,
            "pacman_package": pacman_pkg,
            "pacman_version": pac_info.get("pacman_version") or "",
            "path_masked": _mask_home_path(dist_path) if dist_path else "",
            "issues": issue_ids,
            "cve_aliases": all_cves[:8],
            "severity": severities[0] if severities else "",
            "summary": summaries[0] if summaries else "",
            "fixed_version": fixed_version,
            "fix_available": fix_available,
            "upstream_fix_commit": upstream_fix_commit,
            "issue_details": issue_details,
            "remediation_tr": remediation_tr,
            "status": "affected",
        })

    clean_count = max(0, len(names) - len(affected))
    aff_names = ", ".join(f"{x['name']} {x['version']}" for x in affected[:3])
    return {
        "category": "python_deps",
        "status": "affected" if affected else "audited",
        "total_count": len(names),
        "clean_count": clean_count,
        "positive_control_vulns": len(found[ctrl_idx]),
        "affected_count": len(affected),
        "items": affected,
        "note_tr": (
            f"{len(names)} Python bağımlılığının {clean_count} tanesi temiz; yalnız {len(affected)} pakette ({aff_names}) OSV PyPI kaydı bulundu."
            if affected else f"{len(names)} Python bağımlılığının tamamı ({clean_count}/{len(names)}) OSV PyPI ile denetlendi (bilinen açık yok)."
        ),
    }


# ---------------------------------------------------------------------------
# 2. CachyOS yeniden derlenen paketler (Arch upstream + alt-sürüm şeffaflığı)
# ---------------------------------------------------------------------------
def classify_cachyos_rebuilds(installed: dict[str, str], arch_repo_names: set[str]) -> dict[str, Any]:
    """Arch ile aynı ada sahip CachyOS alt-sürüm derlemelerini (`-1.1` vb.) ayırır."""
    rebuilds = sorted(
        (p, v) for p, v in installed.items()
        if p in arch_repo_names and re.search(r"-\d+\.\d+$", v)
    )
    return {
        "category": "cachyos_rebuilds",
        "status": "unverified" if rebuilds else "audited",
        "count": len(rebuilds),
        "sample": [f"{p} {v}" for p, v in rebuilds[:8]],
        "note_tr": (
            f"{len(rebuilds)} CachyOS yeniden derlemesi Arch Security Tracker üst sürüm çizgisiyle eşleştirilir; "
            "CachyOS'a özgü derleme/yama farkları ayrıca doğrulanamadığından kesin garanti verilmez."
        ),
    }


# ---------------------------------------------------------------------------
# 3. AUR / yabancı paketler (`pacman -Qm`)
# ---------------------------------------------------------------------------
def audit_aur_packages(foreign: dict[str, str] | None = None) -> dict[str, Any]:
    """Arch dışı (`pacman -Qm`) paketleri listeler; bağımsız denetim yoksa 'unverified' bırakır."""
    if foreign is None:
        if not shutil.which("pacman"):
            return {"category": "aur", "status": "not_installed", "count": 0, "items": [],
                    "note_tr": "pacman bulunamadı."}
        r = subprocess.run(["pacman", "-Qm"], capture_output=True, text=True, timeout=5, check=False)
        foreign = {}
        if r.returncode == 0:
            for ln in r.stdout.splitlines():
                parts = ln.strip().split()
                if len(parts) == 2:
                    foreign[parts[0]] = parts[1]
    if not foreign:
        return {"category": "aur", "status": "audited", "count": 0, "items": [],
                "note_tr": "Kurulu AUR/yabancı paket (pacman -Qm) yok."}
    items = [
        {"name": p, "version": v, "status": "unverified",
         "reason_tr": "AUR/yerel paket Arch Security Tracker kapsamında değildir; PKGBUILD ve üretici duyurularından doğrulanmalıdır."}
        for p, v in sorted(foreign.items())
    ]
    return {
        "category": "aur", "status": "unverified", "count": len(items), "items": items,
        "note_tr": f"{len(items)} AUR/yabancı paket otomatik güvenlik kapsamı dışındadır (güvenli ilan edilmez).",
    }


# ---------------------------------------------------------------------------
# 4. Flatpak uygulamaları ve EOL çalışma zamanları (salt okunur)
# ---------------------------------------------------------------------------
def audit_flatpak(run_fn: Callable[..., subprocess.CompletedProcess] = subprocess.run,
                  which_fn: Callable[[str], str | None] = shutil.which) -> dict[str, Any]:
    if not which_fn("flatpak"):
        return {"category": "flatpak", "status": "not_installed", "count": 0, "eol_runtimes": [],
                "note_tr": "Flatpak kurulu değil."}
    try:
        rt_res = run_fn(
            ["flatpak", "list", "--runtime", "--columns=application,branch,options"],
            capture_output=True, text=True, timeout=6, check=False,
        )
        app_res = run_fn(
            ["flatpak", "list", "--app", "--columns=application,version,runtime,origin"],
            capture_output=True, text=True, timeout=6, check=False,
        )
    except Exception as exc:
        return {"category": "flatpak", "status": "unverified", "count": 0, "eol_runtimes": [],
                "note_tr": f"Flatpak listesi okunamadı: {exc}"}

    eol_runtimes: list[str] = []
    for ln in (rt_res.stdout or "").splitlines():
        cols = ln.split("\t")
        if len(cols) >= 3 and "eol" in cols[2].lower():
            eol_runtimes.append(f"{cols[0]}//{cols[1]}")
    apps = [ln.split("\t")[0] for ln in (app_res.stdout or "").splitlines() if ln.strip()]
    if eol_runtimes:
        return {
            "category": "flatpak", "status": "affected", "count": len(apps),
            "eol_runtimes": eol_runtimes,
            "note_tr": f"{len(eol_runtimes)} Flatpak çalışma zamanı destek sonuna (EOL) ulaşmış: {', '.join(eol_runtimes[:4])}.",
        }
    return {
        "category": "flatpak", "status": "unverified" if apps else "audited",
        "count": len(apps), "eol_runtimes": [],
        "note_tr": (
            f"{len(apps)} Flatpak uygulaması bulundu; EOL çalışma zamanı görünmüyor, ancak gömülü kütüphaneler bağımsız taranmaz."
            if apps else "Kurulu Flatpak uygulaması yok."
        ),
    }


# ---------------------------------------------------------------------------
# 5. AppImage uygulamaları (sınırlı, düşük CPU/IO tarama — tüm $HOME taranmaz!)
# ---------------------------------------------------------------------------
def audit_appimages(home_dir: Path | None = None) -> dict[str, Any]:
    home = Path(home_dir) if home_dir is not None else Path.home()
    found: list[dict[str, Any]] = []
    seen: set[Path] = set()
    for rel in _APPIMAGE_DIRS:
        base = home / rel
        if not base.is_dir():
            continue
        for root, dirs, files in os.walk(base):
            depth = len(Path(root).relative_to(base).parts)
            if depth >= 2:
                dirs[:] = []
            for fn in files:
                if not fn.lower().endswith(".appimage"):
                    continue
                p = Path(root) / fn
                rp = p.resolve()
                if rp in seen:
                    continue
                seen.add(rp)
                try:
                    st = os.stat(rp)
                    writable_others = bool(st.st_mode & 0o022)
                except OSError:
                    continue
                found.append({
                    "name": fn,
                    "path_rel": str(p.relative_to(home)) if p.is_relative_to(home) else fn,
                    "size_mib": round(st.st_size / (1024 * 1024), 1),
                    "world_or_group_writable": writable_others,
                    "status": "affected" if writable_others else "unverified",
                })
    if not found:
        return {"category": "appimage", "status": "audited", "count": 0, "items": [],
                "note_tr": "Yaygın kullanıcı dizinlerinde AppImage bulunmadı."}
    risky = [x for x in found if x["world_or_group_writable"]]
    return {
        "category": "appimage",
        "status": "affected" if risky else "unverified",
        "count": len(found),
        "items": found,
        "note_tr": (
            f"{len(found)} AppImage bulundu; {len(risky)} tanesi grup/diğer kullanıcılarca yazılabilir! "
            "AppImage içindeki gömülü kütüphaneler pacman/Arch takipçisiyle taranmaz."
            if risky else
            f"{len(found)} AppImage bulundu. Gömülü kütüphaneler bağımsız izlenmediğinden güvenli ilan edilmez."
        ),
    }


# ---------------------------------------------------------------------------
# 6. Yerel çalıştırılabilir araçlar (`~/.local/bin`, `~/.local/opt`) — ikili ÇALIŞTIRILMAZ!
# ---------------------------------------------------------------------------
def audit_local_executables(home_dir: Path | None = None) -> dict[str, Any]:
    home = Path(home_dir) if home_dir is not None else Path.home()
    local_bin = home / ".local/bin"
    items: list[dict[str, Any]] = []
    if local_bin.is_dir():
        for entry in sorted(local_bin.iterdir()):
            try:
                target = os.path.realpath(entry)
                st = os.stat(target)
                is_writable = bool(st.st_mode & 0o022)
                foreign_owner = st.st_uid not in (0, os.getuid())
            except OSError:
                items.append({"name": entry.name, "status": "unverified", "reason_tr": "Kırık bağlantı veya okunamıyor."})
                continue
            issue = is_writable or foreign_owner
            items.append({
                "name": entry.name,
                "is_symlink": entry.is_symlink(),
                "writable_by_others": is_writable,
                "unexpected_owner": foreign_owner,
                "status": "affected" if issue else "unverified",
                "reason_tr": (
                    "Dosya grup/diğer kullanıcılarca yazılabilir veya beklenmeyen kullanıcıya ait!"
                    if issue else "Kullanıcı alanı aracı; pacman güvenlik takipçisi dışında (kendi güncelleyicisiyle izlenmeli)."
                ),
            })
    risky = [x for x in items if x["status"] == "affected"]
    return {
        "category": "local_executables",
        "status": "affected" if risky else ("unverified" if items else "audited"),
        "count": len(items),
        "items": items,
        "note_tr": (
            f"{len(items)} yerel araçtan {len(risky)} tanesinde izin/sahiplik sorunu saptandı!"
            if risky else
            f"{len(items)} yerel araç (`~/.local/bin`) izleniyor; izin/sahiplik temiz ama güvenlik duyuruları ayrı kaynaktan doğrulanmalıdır."
        ),
    }


# ---------------------------------------------------------------------------
# 7. Codex, AGY ve Computer Use bileşenleri (güvenli sürüm okuma + GitHub kontrolü)
# ---------------------------------------------------------------------------
def audit_ai_and_desktop_components(
    *,
    installed_versions: dict[str, str],
    fetch_fn: Callable[..., Any] = _fetch_json,
    allow_network: bool = True,
) -> dict[str, Any]:
    """`installed_versions`: `{"codex": "0.177.4", "agy": "1.6.1", "computer-use": "v0.7.68"}`."""
    repos = {
        "codex": "openai/codex",
        "computer-use": "agent-sh/computer-use-linux",
        # AGY için kamuya açık doğrulanmış GHSA/OSV deposu yoksa dürüstçe unverified kalır!
    }
    items: list[dict[str, Any]] = []
    any_outdated = False
    for comp, cur_ver in sorted(installed_versions.items()):
        if not cur_ver:
            items.append({"name": comp, "installed": "", "status": "unverified",
                          "reason_tr": "Sürüm okunamadı."})
            continue
        repo = repos.get(comp)
        if not repo or not allow_network:
            items.append({
                "name": comp, "installed": cur_ver, "latest": "", "status": "unverified",
                "reason_tr": (
                    "Bu bileşen için kamuya açık doğrulanmış güvenlik beslemesi yok; güvenli ilan edilmez."
                    if not repo else "Çevrimdışı modda güncel sürüm denetlenmedi."
                ),
            })
            continue
        try:
            rel = fetch_fn(f"https://api.github.com/repos/{repo}/releases/latest")
            latest = str(rel.get("tag_name") or "").strip()
            newer = _is_newer_version(latest, cur_ver)
            if newer:
                any_outdated = True
            items.append({
                "name": comp, "installed": cur_ver, "latest": latest, "repo": repo,
                "status": "outdated_unknown" if newer else "unverified",
                "reason_tr": (
                    f"Daha yeni sürüm mevcut ({latest}); güvenlik içeriği otomatik doğrulanamadığından sürüm notları incelenmelidir."
                    if newer else
                    "Sürüm güncel görünüyor; bağımsız CVE veritabanı bu bileşeni izlemediğinden kesin güvenli ilan edilmez."
                ),
            })
        except Exception as exc:
            items.append({"name": comp, "installed": cur_ver, "latest": "", "status": "unverified",
                          "reason_tr": f"GitHub sürüm kaynağına ulaşılamadı: {exc}"})
    return {
        "category": "ai_and_desktop_components",
        "status": "outdated_unknown" if any_outdated else "unverified",
        "count": len(items),
        "items": items,
        "note_tr": "Codex, AGY ve Computer Use bileşenleri sistem paketlerinden ayrı izlenir; doğrulanamayanlar güvenli sayılmaz.",
    }


EXTENDED_COVERAGE_FILE = "extended-coverage.json"
EXTENDED_REFRESH_S = 24 * 3600


def refresh_extended_coverage_cache(
    runtime_dir: Path,
    *,
    force: bool = False,
    allow_network: bool = True,
) -> dict[str, Any]:
    """Düşük maliyetli 7 kör nokta özetini 24 saatte bir atomik olarak günceller (yeni servis/AI yok)."""
    rt_p = Path(runtime_dir)
    target = (rt_p / EXTENDED_COVERAGE_FILE) if rt_p.name == "actions" else (rt_p / "actions" / EXTENDED_COVERAGE_FILE)
    now = time.time()
    if not force and target.is_file():
        try:
            old = json.loads(target.read_text(encoding="utf-8"))
            if isinstance(old, dict) and 0 <= now - float(old.get("checked_at") or 0) < EXTENDED_REFRESH_S:
                return {"ok": True, "skipped": True, "path": str(target)}
        except (OSError, ValueError):
            pass

    py_rep = audit_python_dependencies(allow_network=allow_network)
    aur_rep = audit_aur_packages()
    fp_rep = audit_flatpak()
    ai_rep = audit_appimages()
    lb_rep = audit_local_executables()

    # Sürüm metaverisini yalnızca güvenli yöntemlerle oku (bilinmeyen ikili çalıştırılmaz)
    comp_vers: dict[str, str] = {}
    codex_link = Path.home() / ".local/bin/codex"
    if codex_link.exists():
        m = re.search(r"/releases/(\d+\.\d+\.\d+)", os.path.realpath(codex_link))
        comp_vers["codex"] = m.group(1) if m else ""
    cu_cur = _yaver_root() / ".tools/computer-use/current"
    if cu_cur.is_file():
        try:
            comp_vers["computer-use"] = cu_cur.read_text(encoding="utf-8").strip()
        except OSError:
            pass
    agy_bin = Path.home() / ".local/bin/agy"
    if agy_bin.is_file():
        comp_vers["agy"] = "installed"
    comp_rep = audit_ai_and_desktop_components(installed_versions=comp_vers, allow_network=allow_network)

    payload = {
        "schema": 1,
        "checked_at": now,
        "categories": {
            "python_deps": py_rep,
            "aur": aur_rep,
            "flatpak": fp_rep,
            "appimage": ai_rep,
            "local_executables": lb_rep,
            "ai_and_desktop_components": comp_rep,
        },
        "status_labels_tr": STATUS_LABELS_TR,
    }
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + ".tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(payload, fh, ensure_ascii=False)
    os.replace(tmp, target)
    return {"ok": True, "skipped": False, "path": str(target), "payload": payload}

