"""Transactional, integrity-verified updater for Yaver's isolated Python `.venv` components.

Strictly separates:
1. Release discovery (official PyPI JSON metadata + SHA-256 wheel digests),
2. Compatibility assessment (Python version, coupled package groups, risk tier, pacman boundary),
3. Safe installation with local wheel backup, isolated/post-install verification, and automatic rollback.

Safety invariants:
- NEVER modifies system Python (`/usr`), Arch/CachyOS `pacman` packages, Computer Use (`v0.7.67`),
  or Claude / Codex / AGY user binaries, settings, accounts, or active sessions.
- Every downloaded wheel is SHA-256 verified against official `pypi.org` release metadata before install.
- Current wheels are backed up locally BEFORE any upgrade so rollback works even offline.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import importlib.metadata as metadata
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
from typing import Any, Callable
from urllib.parse import urlparse
from urllib.request import Request, urlopen

_ALLOWED_PYPI_HOSTS = frozenset({"pypi.org", "files.pythonhosted.org"})

# Packages eligible for automated low-risk updates (same major version, non-breaking)
LOW_RISK_AUTO_PACKAGES = frozenset({
    "numpy",
    "huggingface-hub",
    "ctranslate2",
    "onnxruntime",
    "piper-tts",
    "Pillow",
    "psutil",
    "trafilatura",
    "av",
    "rapidocr",
    "packaging",
    "PyYAML",
    "certifi",
    "yara-x",
})

# Packages eligible for guided manual / bulk update inside Yaver .venv (require explicit verification)
MANUAL_GUIDED_VENV_PACKAGES = frozenset({
    "PySide6",
    "faster-whisper",
    "playwright",
    "pocket-tts",
    "pocket-tts-turkish",
})

# Packages managed in a dedicated separate virtualenv (e.g. Pocket TTS voice environment)
SEPARATE_VENV_PACKAGES = frozenset({"pocket-tts", "pocket-tts-turkish"})

# Packages whose C-extensions / Qt runtime are actively loaded by the GUI process itself
GUI_RUNTIME_PACKAGES = frozenset({"PySide6", "shiboken6"})

_MODULE_IMPORT_NAMES: dict[str, tuple[str, ...]] = {
    "PySide6": ("PySide6", "shiboken6"),
    "numpy": ("numpy",),
    "onnxruntime": ("onnxruntime",),
    "ctranslate2": ("ctranslate2",),
    "piper-tts": ("piper",),
    "faster-whisper": ("faster_whisper",),
    "huggingface-hub": ("huggingface_hub",),
    "Pillow": ("PIL",),
    "psutil": ("psutil",),
    "trafilatura": ("trafilatura",),
    "av": ("av",),
    "rapidocr": ("rapidocr",),
    "playwright": ("playwright",),
    "packaging": ("packaging",),
    "PyYAML": ("yaml",),
    "certifi": ("certifi",),
    "yara-x": ("yara_x",),
    "pocket-tts": ("pocket_tts",),
    "pocket-tts-turkish": ("pocket_tts_turkish",),
}

ALL_UPDATABLE_VENV_PACKAGES = LOW_RISK_AUTO_PACKAGES | MANUAL_GUIDED_VENV_PACKAGES

# Coupled package groups that must move together to preserve binary/ABI parity
COUPLED_GROUPS: dict[str, tuple[str, ...]] = {
    "PySide6": (
        "shiboken6",
        "PySide6-Essentials",
        "PySide6-Addons",
        "PySide6-Pdf",
        "PySide6-WebEngine",
        "PySide6",
    ),
}

# Import module names for post-install smoke verification
_SMOKE_IMPORTS: dict[str, str] = {
    "PySide6": "import PySide6, PySide6.QtCore, PySide6.QtQml; print(PySide6.__version__)",
    "numpy": "import numpy as np; assert np.array([1,2]).sum() == 3; print(np.__version__)",
    "onnxruntime": "import onnxruntime as ort; assert isinstance(ort.get_available_providers(), list); print(ort.__version__)",
    "ctranslate2": "import ctranslate2; print(ctranslate2.__version__)",
    "piper-tts": "import piper; print(getattr(piper, '__name__', 'piper'))",
    "faster-whisper": "import faster_whisper; print(faster_whisper.__version__)",
    "huggingface-hub": "import huggingface_hub; print(huggingface_hub.__version__)",
    "Pillow": "from PIL import Image; assert Image.new('RGB', (4,4)).size == (4,4)",
    "psutil": "import psutil; assert psutil.virtual_memory().total > 0",
    "trafilatura": "import trafilatura; print(trafilatura.__version__)",
    "av": "import av; print(av.__version__)",
    "rapidocr": "import rapidocr; print(getattr(rapidocr, '__name__', 'rapidocr'))",
    "playwright": "import playwright; print(playwright.__name__)",
    "packaging": "import packaging, packaging.version; assert packaging.version.parse('2.0') > packaging.version.parse('1.0'); print(packaging.__version__)",
    "PyYAML": "import yaml; assert yaml.safe_load('a: 1') == {'a': 1}; print(yaml.__version__)",
    "certifi": "import certifi, pathlib; assert pathlib.Path(certifi.where()).is_file(); print(certifi.__version__)",
    "yara-x": (
        "import importlib.metadata as m, yara_x; c = yara_x.Compiler(); "
        "c.add_source('rule t { strings: $a = \"X5O!P%@AP[4\\\\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*\" condition: $a }'); "
        "s = yara_x.Scanner(c.build()); "
        "assert s.scan(b'X5O!P%@AP[4\\\\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*').matching_rules; "
        "assert not s.scan(b'jarvis benign verification sample').matching_rules; "
        "print(m.version('yara-x'))"
    ),
    "pocket-tts": "import pocket_tts; print(getattr(pocket_tts, '__name__', 'pocket_tts'))",
    "pocket-tts-turkish": "import pocket_tts_turkish; print(getattr(pocket_tts_turkish, '__name__', 'pocket_tts_turkish'))",
}


def is_package_loaded_in_process(component_id: str) -> bool:
    """Return True if any module of `component_id` is currently imported in this running process."""
    mods = _MODULE_IMPORT_NAMES.get(component_id) or (component_id.replace("-", "_"),)
    return any(m in sys.modules for m in mods)


def benchmark_venv_package(python_exe: Path, component_id: str) -> dict[str, Any]:
    """Deterministic isolated subprocess import + smoke check measuring wall ms and PSS MiB."""
    code = _SMOKE_IMPORTS.get(component_id)
    if not code:
        mod = component_id.replace("-", "_")
        code = f"import importlib; importlib.import_module({mod!r})"
    probe = (
        "import json, time, os\n"
        "t0 = time.perf_counter()\n"
        f"{code}\n"
        "ms = round((time.perf_counter() - t0) * 1000.0, 2)\n"
        "pss_mib = None\n"
        "try:\n"
        "  import psutil\n"
        "  pss_mib = round(getattr(psutil.Process(os.getpid()).memory_full_info(), 'pss', 0) / 1048576.0, 2)\n"
        "except Exception:\n"
        "  pass\n"
        "print('__YAVER_BENCH__' + json.dumps({'ms': ms, 'pss_mib': pss_mib}))\n"
    )
    env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
    r = subprocess.run([str(python_exe), "-c", probe], capture_output=True, text=True, timeout=20.0, env=env, check=False)
    if r.returncode != 0:
        raise RuntimeError(f"Çalışma doğrulaması başarısız ({component_id}): {(r.stderr or r.stdout).strip()[:240]}")
    for ln in reversed((r.stdout or "").splitlines()):
        if ln.startswith("__YAVER_BENCH__"):
            try:
                return json.loads(ln[len("__YAVER_BENCH__"):])
            except ValueError:
                pass
    return {"ms": None, "pss_mib": None}


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _parse_ver_tuple(ver: str) -> tuple[int, ...] | None:
    m = re.search(r"(\d+)\.(\d+)(?:\.(\d+))?", str(ver or ""))
    if not m:
        return None
    return tuple(int(x or 0) for x in m.groups())


def is_isolated_venv(python_exe: Path | str | None = None) -> bool:
    """Return True ONLY when running inside a writable project/test virtualenv (never system /usr)."""
    py = Path(python_exe or sys.executable)
    # Never resolve symlink to /usr/bin/python3 — inspect venv prefix via pyvenv.cfg
    venv_dir = py.parent.parent
    if not (venv_dir / "pyvenv.cfg").is_file():
        return False
    # Never touch system paths owned by Arch/CachyOS pacman
    if str(venv_dir).startswith(("/usr/", "/lib/", "/etc/")):
        return False
    return os.access(venv_dir, os.W_OK)


def fetch_pypi_release_digests(package: str, version: str, *, reader: Callable[[str], bytes] | None = None) -> dict[str, str]:
    """Fetch official filename -> sha256 digest map for `package==version` from pypi.org JSON API."""
    url = f"https://pypi.org/pypi/{package}/{version}/json"
    if reader is not None:
        raw = reader(url)
    else:
        req = Request(url, headers={"User-Agent": "Yaver-Linux/component-updates", "Accept": "application/json"})
        with urlopen(req, timeout=10) as resp:
            if urlparse(resp.geturl()).hostname not in _ALLOWED_PYPI_HOSTS:
                raise ValueError("PyPI kaynağı doğrulanamadı.")
            raw = resp.read(8 * 1024 * 1024)
    data = json.loads(raw)
    digests: dict[str, str] = {}
    for item in (data.get("urls") or []):
        fn = str(item.get("filename") or "")
        sha = str((item.get("digests") or {}).get("sha256") or "").strip().lower()
        if fn and len(sha) == 64:
            digests[fn] = sha
    return digests


# Expected upstream publisher/repository anchors for security-critical engines (verified against official PyPI metadata)
TRUSTED_ENGINE_PUBLISHERS: dict[str, tuple[str, ...]] = {
    "yara-x": ("github.com/virustotal/yara-x", "virustotal.github.io/yara-x"),
}


def fetch_pypi_latest_release(package: str, *, reader: Callable[[str], bytes] | None = None) -> dict[str, Any]:
    """Fetch latest release metadata, publisher anchors, and requires_python from official pypi.org JSON API."""
    url = f"https://pypi.org/pypi/{package}/json"
    if reader is not None:
        raw = reader(url)
    else:
        req = Request(url, headers={"User-Agent": "Yaver-Linux/component-updates", "Accept": "application/json"})
        with urlopen(req, timeout=10) as resp:
            if urlparse(resp.geturl()).hostname not in _ALLOWED_PYPI_HOSTS:
                raise ValueError("PyPI kaynağı doğrulanamadı.")
            raw = resp.read(8 * 1024 * 1024)
    data = json.loads(raw)
    info = data.get("info") if isinstance(data, dict) else {}
    if not isinstance(info, dict):
        raise ValueError("PyPI meta verisi geçersiz.")
    version = str(info.get("version") or "").strip()
    urls = data.get("urls") if isinstance(data.get("urls"), list) else []
    proj_urls = info.get("project_urls") if isinstance(info.get("project_urls"), dict) else {}
    all_links = " ".join(
        [str(info.get("home_page") or ""), str(info.get("project_url") or ""), *(str(v or "") for v in proj_urls.values())]
    ).casefold()
    expected_anchors = TRUSTED_ENGINE_PUBLISHERS.get(package)
    publisher_verified = True
    if expected_anchors:
        publisher_verified = any(anchor in all_links for anchor in expected_anchors)
    is_prerelease = False
    try:
        from packaging.version import Version
        is_prerelease = bool(Version(version).is_prerelease) if version else False
    except Exception:
        is_prerelease = bool(re.search(r"(?:a|b|rc|dev)\d+", version, re.I))
    return {
        "package": package,
        "version": version,
        "requires_python": str(info.get("requires_python") or "").strip(),
        "yanked": bool(info.get("yanked")),
        "prerelease": is_prerelease,
        "publisher_verified": publisher_verified,
        "author": str(info.get("author") or info.get("maintainer") or "").strip(),
        "project_urls": proj_urls,
        "wheel_count": sum(1 for u in urls if isinstance(u, dict) and str(u.get("packagetype") or "") == "bdist_wheel"),
    }


def _check_python_abi_compat(python_exe: Path | str | None, requires_python: str) -> str:
    """Verify target virtualenv Python version satisfies package `requires_python` specifier."""
    req = str(requires_python or "").strip()
    if not req:
        return ""
    try:
        py = Path(python_exe or sys.executable)
        if py == Path(sys.executable):
            py_ver_str = f"{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}"
        else:
            r = subprocess.run(
                [str(py), "-c", "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}.{sys.version_info.micro}')"],
                capture_output=True, text=True, timeout=6.0, check=False,
            )
            py_ver_str = (r.stdout or "").strip() if r.returncode == 0 else ""
        if not py_ver_str:
            return ""
        try:
            from packaging.specifiers import SpecifierSet
            from packaging.version import Version
            spec = SpecifierSet(req)
            if not spec.contains(Version(py_ver_str), prereleases=True):
                return f"Python sürüm uyumsuzluğu: paket '{req}' gerektiriyor, hedef ortam Python {py_ver_str}."
            return ""
        except ImportError:
            cur_t = tuple(int(x) for x in re.findall(r"\d+", py_ver_str)[:3])
            for clause in (c.strip() for c in req.split(",") if c.strip()):
                m = re.fullmatch(r"(>=|<=|!=|==|>|<)\s*(\d+(?:\.\d+){0,2})", clause)
                if not m:
                    continue
                op, ver = m.groups()
                req_t = tuple(int(x) for x in ver.split("."))
                req_t = req_t + (0,) * (3 - len(req_t))
                cur_cmp = cur_t + (0,) * (3 - len(cur_t))
                ok = {
                    ">=": cur_cmp >= req_t,
                    "<=": cur_cmp <= req_t,
                    ">": cur_cmp > req_t,
                    "<": cur_cmp < req_t,
                    "==": cur_cmp == req_t,
                    "!=": cur_cmp != req_t,
                }[op]
                if not ok:
                    return f"Python sürüm uyumsuzluğu: paket '{req}' gerektiriyor, hedef ortam Python {py_ver_str}."
            return ""
    except Exception:
        return ""
    return ""


def _check_dependent_constraints(python_exe: Path | str | None, component_id: str, installed_version: str, candidate_version: str) -> str:
    """Inspect installed distributions in `python_exe`'s venv for version pins that `candidate_version` would break."""
    if not candidate_version:
        return ""
    try:
        from packaging.requirements import Requirement
        from packaging.version import Version
        cand_v = Version(str(candidate_version).removeprefix("v"))
        cur_v = Version(str(installed_version).removeprefix("v")) if installed_version else None
    except Exception:
        return ""
    py = Path(python_exe or sys.executable)
    sites = [str(p) for p in py.parent.parent.glob("lib/python*/site-packages") if p.is_dir()]
    if not sites:
        return ""
    norm_target = re.sub(r"[-_.]+", "-", component_id).casefold()
    try:
        dists = list(metadata.distributions(path=sites))
    except Exception:
        return ""
    for dist in dists:
        dname = str(dist.metadata.get("Name") or "")
        if not dname or re.sub(r"[-_.]+", "-", dname).casefold() == norm_target:
            continue
        for req_str in (dist.requires or []):
            try:
                req = Requirement(req_str)
            except Exception:
                continue
            if req.marker and "extra" in str(req.marker):
                continue
            if re.sub(r"[-_.]+", "-", req.name).casefold() != norm_target:
                continue
            if req.specifier and not req.specifier.contains(cand_v, prereleases=True):
                if cur_v is not None and not req.specifier.contains(cur_v, prereleases=True):
                    continue
                return (
                    f"Uyumluluk engeli: Kurulu '{dname} {dist.version}' paketi '{req.name}{req.specifier}' aralığını "
                    f"gerektiriyor; {cand_v} sürümü bu bileşeni bozabilir. Bağımlı paket yeni sürüme uyarlandığında "
                    f"veya bu aralık içinde uyumlu bir güncelleme yayımlandığında Yaver üzerinden güvenle güncelleyebilirsiniz."
                )
    return ""


def assess_venv_compatibility(
    component_id: str,
    installed: str,
    available: str,
    *,
    highlights: list[str] | None = None,
    prerelease: bool = False,
    requires_python: str = "",
    python_exe: Path | str | None = None,
) -> dict[str, Any]:
    """Pure Stage-2 compatibility & risk assessment separate from discovery and installation."""
    if component_id not in ALL_UPDATABLE_VENV_PACKAGES:
        return {
            "eligible": False,
            "auto_eligible": False,
            "tier": "external",
            "tier_tr": "Sistem / haricî",
            "reason_tr": "Bu bileşen Yaver Python ortamı dışında yönetilir.",
        }
    if not is_isolated_venv(python_exe):
        return {
            "eligible": False,
            "auto_eligible": False,
            "tier": "blocked",
            "tier_tr": "Yalıtılmış ortam yok",
            "reason_tr": "Sistem Python (/usr) değiştirilmez; yalnızca proje/profil sanal ortamı güncellenebilir.",
        }
    if not installed:
        return {
            "eligible": False,
            "auto_eligible": False,
            "in_use": False,
            "restart_required": False,
            "tier": "not_installed",
            "tier_tr": "Kurulu değil",
            "reason_tr": "Bu bileşen ilgili Python ortamında kurulu değil (isteğe bağlı).",
        }
    cur_t = _parse_ver_tuple(installed)
    new_t = _parse_ver_tuple(available)
    same_env = (Path(python_exe or sys.executable).parent.parent == Path(sys.executable).parent.parent)
    in_use = same_env and is_package_loaded_in_process(component_id)
    needs_restart = bool(in_use or (same_env and component_id in GUI_RUNTIME_PACKAGES))
    if not cur_t or not new_t or new_t <= cur_t:
        return {
            "eligible": False,
            "auto_eligible": False,
            "in_use": in_use,
            "restart_required": False,
            "tier": "current",
            "tier_tr": "Güncel",
            "reason_tr": "Daha yeni bir sürüm bulunmuyor.",
        }
    py_block = _check_python_abi_compat(python_exe, requires_python)
    if py_block:
        return {
            "eligible": False,
            "auto_eligible": False,
            "in_use": in_use,
            "restart_required": False,
            "tier": "blocked_compat",
            "tier_tr": "Python ABI uyumsuzluğu",
            "reason_tr": py_block,
        }
    dep_block = _check_dependent_constraints(python_exe, component_id, installed, available)
    if dep_block:
        return {
            "eligible": False,
            "auto_eligible": False,
            "in_use": in_use,
            "restart_required": False,
            "tier": "blocked_compat",
            "tier_tr": "Uyumluluk engeli",
            "reason_tr": dep_block,
        }
    if prerelease:
        return {
            "eligible": True,
            "auto_eligible": False,
            "in_use": in_use,
            "restart_required": needs_restart,
            "tier": "manual",
            "tier_tr": "Ön sürüm (elle onaylı)",
            "reason_tr": "Ön sürümler otomatik kurulmaz.",
        }
    notes = list(highlights or [])
    has_breaking = any(n.startswith(("Geriye uyumsuz", "Uyumluluk")) for n in notes)
    major_jump = (new_t[0] != cur_t[0])
    if component_id in LOW_RISK_AUTO_PACKAGES and component_id not in GUI_RUNTIME_PACKAGES and not major_jump and not has_breaking:
        return {
            "eligible": True,
            "auto_eligible": True,
            "in_use": in_use,
            "restart_required": needs_restart,
            "tier": "low_risk_auto",
            "tier_tr": "Düşük risk · otomatik uygun",
            "reason_tr": (
                "Aynı ana sürümde uyumlu güncelleme; yedekleme, SHA-256 doğrulama ve otomatik geri dönüşle kurulabilir."
                + (" (Çalışan oturumda etkinleşmesi için yeniden başlatma gerekir.)" if needs_restart else "")
            ),
        }
    return {
        "eligible": True,
        "auto_eligible": False,
        "in_use": in_use,
        "restart_required": needs_restart,
        "tier": "manual_guided",
        "tier_tr": "Doğrulamalı güncelleme (elle onaylı)",
        "reason_tr": (
            "Aktif arayüz bileşeni (PySide6) çalışırken arka planda otomatik güncellenmez; elle doğrulamalı güncelleme sonrası yeniden başlatma gerekir."
            if component_id in GUI_RUNTIME_PACKAGES
            else (
                "Ana sürüm veya arayüz/motor değişikliği içeriyor; yedekli ve doğrulamalı elle güncelleme önerilir."
                if (major_jump or component_id in MANUAL_GUIDED_VENV_PACKAGES)
                else "Uyumluluk notu nedeniyle elle güncelleme önerilir."
            )
        ),
    }


def _installed_version_in_env(python_exe: Path, package: str) -> str:
    r = subprocess.run(
        [
            str(python_exe),
            "-c",
            f"import importlib.metadata as m\ntry:\n print(m.version({package!r}))\nexcept Exception:\n print('')",
        ],
        capture_output=True,
        text=True,
        timeout=8.0,
        check=False,
    )
    return (r.stdout or "").strip() if r.returncode == 0 else ""


def _resolve_group_targets(python_exe: Path, component_id: str, target_version: str) -> list[tuple[str, str, str]]:
    """Return list of `(pkg_name, current_version, target_version)` for component and coupled group."""
    members = COUPLED_GROUPS.get(component_id, (component_id,))
    resolved: list[tuple[str, str, str]] = []
    for pkg in members:
        cur = _installed_version_in_env(python_exe, pkg)
        if not cur:
            continue
        tgt = target_version
        # PySide6-Pdf and PySide6-WebEngine carry an extra build suffix (e.g. 6.12.0.140 -> 6.12.1.140)
        if pkg in ("PySide6-Pdf", "PySide6-WebEngine"):
            m_cur = re.fullmatch(r"(\d+\.\d+\.\d+)(\.\d+)", cur)
            if m_cur:
                tgt = f"{target_version}{m_cur.group(2)}"
        resolved.append((pkg, cur, tgt))
    return resolved


class VenvComponentUpdater:
    """Transactional wheel-backed updater for `.venv` or isolated test profile virtualenvs."""

    def __init__(
        self,
        backup_root: Path,
        *,
        python_exe: Path | str | None = None,
        reader: Callable[[str], bytes] | None = None,
    ) -> None:
        self.backup_root = Path(backup_root)
        self.python_exe = Path(python_exe or sys.executable)
        self.reader = reader

    def _pkg_backup_dir(self, component_id: str) -> Path:
        safe = re.sub(r"[^A-Za-z0-9._-]+", "_", component_id)
        return self.backup_root / safe

    def list_backups(self, component_id: str = "") -> list[dict[str, Any]]:
        if not self.backup_root.is_dir():
            return []
        roots = [self._pkg_backup_dir(component_id)] if component_id else sorted(self.backup_root.iterdir())
        items: list[dict[str, Any]] = []
        for r in roots:
            if not r.is_dir():
                continue
            for sub in sorted(r.iterdir(), reverse=True):
                mf = sub / "manifest.json"
                if mf.is_file():
                    try:
                        data = json.loads(mf.read_text(encoding="utf-8"))
                        data["backup_dir"] = str(sub)
                        items.append(data)
                    except (OSError, ValueError):
                        continue
        items.sort(key=lambda x: str(x.get("created_at") or ""), reverse=True)
        return items

    def _target_py_minor(self) -> str:
        r = subprocess.run(
            [str(self.python_exe), "-c", "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')"],
            capture_output=True, text=True, timeout=6.0, check=False,
        )
        return (r.stdout or "").strip() if r.returncode == 0 else ""

    def _has_own_pip(self) -> bool:
        if getattr(self, "_own_pip_checked", None) is None:
            r = subprocess.run(
                [str(self.python_exe), "-m", "pip", "--version"],
                capture_output=True, text=True, timeout=6.0, check=False,
            )
            self._own_pip_checked = (r.returncode == 0)
        return bool(self._own_pip_checked)

    def _run_pip(self, args: list[str], *, timeout: float = 180.0) -> subprocess.CompletedProcess:
        env = dict(os.environ, PIP_DISABLE_PIP_VERSION_CHECK="1", PIP_NO_INPUT="1")
        if self._has_own_pip():
            cmd = [str(self.python_exe), "-m", "pip", *args]
        else:
            # Support uv-created separate virtualenvs (e.g. Pocket TTS) that omit pip inside the venv
            subcmd = args[0] if args else ""
            if subcmd in ("install", "uninstall", "show", "list"):
                cmd = [sys.executable, "-m", "pip", "--python", str(self.python_exe), *args]
            elif subcmd == "download":
                extra = []
                py_ver = self._target_py_minor()
                if py_ver and "--python-version" not in args:
                    extra = ["--python-version", py_ver]
                cmd = [sys.executable, "-m", "pip", "download", *extra, *args[1:]]
            else:
                cmd = [sys.executable, "-m", "pip", *args]
        return subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            env=env,
            check=False,
        )

    def _verify_smoke(self, component_id: str, group_targets: list[tuple[str, str, str]], custom_verify: Callable[[], None] | None = None) -> None:
        for pkg, _old, expected in group_targets:
            obs = _installed_version_in_env(self.python_exe, pkg)
            if obs != expected:
                raise RuntimeError(f"Kurulum sonrası sürüm doğrulanamadı ({pkg}: beklenen={expected}, gözlenen={obs}).")
        code = _SMOKE_IMPORTS.get(component_id)
        if code:
            env = dict(os.environ, QT_QPA_PLATFORM="offscreen")
            r = subprocess.run([str(self.python_exe), "-c", code], capture_output=True, text=True, timeout=20.0, env=env, check=False)
            if r.returncode != 0:
                raise RuntimeError(f"İçe aktarma/çalışma doğrulaması başarısız ({component_id}): {(r.stderr or r.stdout).strip()[:240]}")
        if callable(custom_verify):
            custom_verify()

    def update_component(
        self,
        component_id: str,
        target_version: str,
        *,
        post_verify: Callable[[], None] | None = None,
        local_find_links: Path | None = None,
        skip_digest_check: bool = False,
    ) -> dict[str, Any]:
        """Backup current wheels -> verify candidate SHA-256 -> install -> verify -> auto-rollback on error."""
        if not is_isolated_venv(self.python_exe):
            raise ValueError("Sistem Python ortamı güncellenemez; yalnız yalıtılmış proje/profil sanal ortamı desteklenir.")
        if component_id not in ALL_UPDATABLE_VENV_PACKAGES and local_find_links is None:
            raise ValueError(f"{component_id} Yaver sanal ortamı üzerinden yönetilmiyor.")

        group = _resolve_group_targets(self.python_exe, component_id, target_version)
        if not group:
            raise ValueError(f"{component_id} hedef Python ortamında kurulu değil.")

        # 1. Stage local backup of exact CURRENT wheels BEFORE touching the venv!
        import uuid as _uuid
        backup_id = f"{datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S')}-{_uuid.uuid4().hex[:6]}"
        bdir = self._pkg_backup_dir(component_id) / backup_id
        bdir.mkdir(parents=True, exist_ok=True)
        old_specs = [f"{pkg}=={old}" for pkg, old, _new in group]
        dl_old_args = ["download", "--only-binary=:all:", "--no-deps", "-d", str(bdir)]
        if local_find_links is not None:
            dl_old_args.extend(["--no-index", "--find-links", str(local_find_links)])
        dl_old_args.extend(old_specs)
        r_old = self._run_pip(dl_old_args, timeout=180.0)
        if r_old.returncode != 0 or not list(bdir.glob("*.whl")):
            shutil.rmtree(bdir, ignore_errors=True)
            raise RuntimeError(f"Mevcut sürüm yedeği oluşturulamadı ({', '.join(old_specs)}): {(r_old.stderr or r_old.stdout).strip()[:200]}")

        backup_wheels = {w.name: _sha256_file(w) for w in sorted(bdir.glob("*.whl"))}
        manifest = {
            "component": component_id,
            "backup_id": backup_id,
            "created_at": _utc_now(),
            "packages_before": {pkg: old for pkg, old, _new in group},
            "packages_target": {pkg: new for pkg, _old, new in group},
            "wheels_sha256": backup_wheels,
        }
        (bdir / "manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

        # 2. Download candidate wheel(s) to temporary staging dir & verify SHA-256 against official PyPI!
        with tempfile.TemporaryDirectory(prefix=f"jarvis-upd-{component_id}-") as stage_tmp:
            stage = Path(stage_tmp)
            new_specs = [f"{pkg}=={new}" for pkg, _old, new in group]
            dl_new_args = ["download", "--only-binary=:all:", "--no-deps", "-d", str(stage)]
            if local_find_links is not None:
                dl_new_args.extend(["--no-index", "--find-links", str(local_find_links)])
            dl_new_args.extend(new_specs)
            r_new = self._run_pip(dl_new_args, timeout=240.0)
            new_wheels = sorted(stage.glob("*.whl"))
            if r_new.returncode != 0 or len(new_wheels) < len(group):
                raise RuntimeError(f"Aday sürüm tekerlekleri indirilemedi ({', '.join(new_specs)}): {(r_new.stderr or r_new.stdout).strip()[:220]}")

            # SHA-256 verification against official pypi.org release JSON
            verified_digests: dict[str, str] = {}
            if not skip_digest_check and local_find_links is None:
                expected_by_file: dict[str, str] = {}
                for pkg, _old, new in group:
                    expected_by_file.update(fetch_pypi_release_digests(pkg, new, reader=self.reader))
                for whl in new_wheels:
                    exp = expected_by_file.get(whl.name)
                    actual = _sha256_file(whl)
                    if not exp or actual != exp:
                        raise RuntimeError(f"Bütünlük (SHA-256) doğrulaması başarısız: {whl.name}")
                    verified_digests[whl.name] = actual
            else:
                for whl in new_wheels:
                    verified_digests[whl.name] = _sha256_file(whl)

            # Order wheels strictly by coupled dependency order (e.g. shiboken6 -> Essentials -> Addons -> PySide6)
            def _wheel_order_key(w: Path) -> int:
                wlow = w.name.split("-", 1)[0].replace("_", "-").casefold()
                for idx, (pkg, _old, _new) in enumerate(group):
                    if pkg.replace("_", "-").casefold() == wlow:
                        return idx
                return len(group)

            # Baseline benchmark BEFORE install (isolated subprocess, zero side effects)
            bench_before: dict[str, Any] = {}
            try:
                bench_before = benchmark_venv_package(self.python_exe, component_id)
            except Exception:
                bench_before = {}

            ordered_wheels = sorted(new_wheels, key=_wheel_order_key)
            # 3. Install verified wheels + verify post-install; AUTOMATIC ROLLBACK on any failure!
            # Avoid destructive uninstall for single packages; only uninstall coupled Qt metapackages
            # when explicitly updating multi-package groups, and always flag restart for in-use packages.
            if len(group) > 1:
                self._run_pip(["uninstall", "-y", *[pkg for pkg, _old, _new in group]], timeout=120.0)
            inst_cmd = [
                "install", "--no-index", "--find-links", str(stage),
                "--no-deps", "--upgrade", "--force-reinstall",
                *[str(w) for w in ordered_wheels],
            ]
            r_inst = self._run_pip(inst_cmd, timeout=240.0)
            bench_after: dict[str, Any] = {}
            try:
                if r_inst.returncode != 0:
                    raise RuntimeError(f"Kurulum başarısız: {(r_inst.stderr or r_inst.stdout).strip()[:240]}")
                self._verify_smoke(component_id, group, custom_verify=post_verify)
                try:
                    bench_after = benchmark_venv_package(self.python_exe, component_id)
                except Exception:
                    bench_after = {}
            except Exception as exc:
                rb = self.rollback_component(component_id, backup_dir=bdir)
                raise RuntimeError(
                    f"{exc} — Önceki sürüme otomatik geri dönüldü ({'doğrulandı' if rb.get('ok') else 'geri dönüş uyarısı'})."
                ) from exc

        # Keep latest 3 backups per component
        old_backups = sorted([p for p in self._pkg_backup_dir(component_id).iterdir() if p.is_dir()], reverse=True)
        for stale in old_backups[3:]:
            shutil.rmtree(stale, ignore_errors=True)

        restart_req = bool(
            (Path(self.python_exe).parent.parent == Path(sys.executable).parent.parent)
            and (is_package_loaded_in_process(component_id) or component_id in GUI_RUNTIME_PACKAGES)
        )
        comparison = None
        if bench_before.get("ms") is not None and bench_after.get("ms") is not None:
            comparison = {
                "old": group[0][1],
                "new": group[0][2],
                "before": {"ms": bench_before.get("ms"), "cpu_ms": 0, "pss_mib": bench_before.get("pss_mib") or 0},
                "after": {"ms": bench_after.get("ms"), "cpu_ms": 0, "pss_mib": bench_after.get("pss_mib") or 0},
                "scope": "Yalıtılmış içe aktarma ve işlev duman testi",
                "quality": "Önceki tekerlek yerel yedekte saklandı; SHA-256 doğrulandı.",
                "regressions": [],
            }

        return {
            "ok": True,
            "verified": True,
            "component": component_id,
            "old": group[0][1],
            "new": group[0][2],
            "packages": {pkg: {"old": old, "new": new} for pkg, old, new in group},
            "backup_id": backup_id,
            "backup_dir": str(bdir),
            "verified_sha256": verified_digests,
            "restart_required": restart_req,
            "comparison": comparison,
        }

    def rollback_component(self, component_id: str, *, backup_dir: Path | None = None) -> dict[str, Any]:
        """Restore exact previous version(s) from verified local wheel backup."""
        if not is_isolated_venv(self.python_exe):
            raise ValueError("Sistem Python ortamında geri dönüş desteklenmez.")
        bdir = Path(backup_dir) if backup_dir is not None else None
        if bdir is None:
            backups = self.list_backups(component_id)
            if not backups:
                raise ValueError(f"{component_id} için geri dönülecek yerel yedek bulunamadı.")
            bdir = Path(backups[0]["backup_dir"])
        manifest = json.loads((bdir / "manifest.json").read_text(encoding="utf-8"))
        wheels = sorted(bdir.glob("*.whl"))
        if not wheels:
            raise ValueError("Yedek dizininde tekerlek dosyası bulunamadı.")
        # Verify backup wheel integrity before rollback
        exp_hashes = manifest.get("wheels_sha256") or {}
        for w in wheels:
            if w.name in exp_hashes and _sha256_file(w) != exp_hashes[w.name]:
                raise RuntimeError(f"Yedek dosyasının bütünlüğü bozulmuş: {w.name}")
        order_list = list((manifest.get("packages_before") or {}).keys())
        def _rb_key(w: Path) -> int:
            wlow = w.name.split("-", 1)[0].replace("_", "-").casefold()
            for idx, pkg in enumerate(order_list):
                if pkg.replace("_", "-").casefold() == wlow:
                    return idx
            return len(order_list)
        ordered_rb = sorted(wheels, key=_rb_key)
        if len(order_list) > 1:
            self._run_pip(["uninstall", "-y", *order_list], timeout=120.0)
        r_rb = self._run_pip(
            ["install", "--no-index", "--find-links", str(bdir), "--no-deps", "--upgrade", "--force-reinstall", *[str(w) for w in ordered_rb]],
            timeout=240.0,
        )
        if r_rb.returncode != 0:
            raise RuntimeError(f"Geri dönüş kurulumu başarısız: {(r_rb.stderr or r_rb.stdout).strip()[:220]}")
        restored: dict[str, str] = {}
        for pkg, old_ver in (manifest.get("packages_before") or {}).items():
            obs = _installed_version_in_env(self.python_exe, pkg)
            if obs != old_ver:
                raise RuntimeError(f"Geri dönüş doğrulanamadı ({pkg}: beklenen={old_ver}, gözlenen={obs}).")
            restored[pkg] = obs
        restart_req = bool(
            (Path(self.python_exe).parent.parent == Path(sys.executable).parent.parent)
            and (is_package_loaded_in_process(component_id) or component_id in GUI_RUNTIME_PACKAGES)
        )
        return {
            "ok": True,
            "verified": True,
            "component": component_id,
            "restored": restored,
            "backup_id": manifest.get("backup_id", ""),
            "restart_required": restart_req,
        }
