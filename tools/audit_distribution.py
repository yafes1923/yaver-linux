#!/usr/bin/env python3
"""Yaver Linux — dağıtım güvenlik denetimi (sdist, wheel ve ``git ls-files``).

Yayın öncesi şunları tarar ve bulgu varsa sıfırdan farklı çıkış koduyla döner:

* API anahtarı / erişim belirteci kalıpları (``sk-``, ``ghp_``, ``github_pat_``, ``AIza``,
  ``xox?-``, ``AKIA``), özel anahtar başlıkları (``-----BEGIN … PRIVATE KEY-----``) ve diğer
  ``-----BEGIN`` blokları (açık anahtar ve sertifika hariç),
* ``/home/<kullanıcı>`` kişisel yolları (sentetik test kullanıcıları izinli listededir),
* ``.sqlite``/``.db``/WAL/çerez dosyaları, ``.dev/``, ``.runtime/``, ``.models/``, ``.tools/``,
  ``.venv/`` dizinleri, onaylı dizinler dışındaki ekran görüntüleri,
* imzalama özel anahtarları (``.pem``/``.key``/``.p12``/``.hmac_key`` …), log ve geçici dosyalar,
* dosya izinleri (herkesçe yazılabilir yok; yürütülebilirler beklenen listede), arşivde
  sembolik bağlantı / yol taşması,
* onaylı logo SHA-256 özetleri, ``LICENSE`` ve ``THIRD_PARTY_NOTICES`` varlığı,
* sürüm tutarlılığı ve ``tools/prepare_release.py`` CycloneDX SBOM üretimiyle bağımlılık uyumu.

Çıktı: JSON (``--json DOSYA`` veya ``--json -``) + Türkçe özet. Bulgu metinlerinde gizli
değerin kendisi yazılmaz; yalnız ilk birkaç karakter maskelenmiş olarak gösterilir.

Kullanım::

    python3 tools/audit_distribution.py --git
    python3 tools/audit_distribution.py --sdist dist/yaver_linux-0.1.0.tar.gz --wheel dist/yaver_linux-0.1.0-py3-none-any.whl
"""
from __future__ import annotations

import argparse
from dataclasses import asdict, dataclass, field
import fnmatch
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import subprocess
import sys
import tarfile
from typing import Callable, Iterable, Iterator
import zipfile

REPO_ROOT = Path(__file__).resolve().parents[1]

APPROVED_LOGO_SHA256 = {
    "yaver-linux.png": "1d084a9eb299f5a461b7f3318de164e3d04b330275d25eb54d477f389deb82bb",
    "yaver-linux.svg": "ad059e49bba39ebbcc49f00b7e127e4801491ba8dbe662cd63f580480e2aaeb6",
}
# Kaynak (git/sdist) ve wheel içindeki onaylı logo yolları.
LOGO_DIRS_SOURCE = ("assets", "src/yaver_linux/assets")
LOGO_DIRS_WHEEL = ("yaver_linux/assets",)

# Yürütülebilir olması beklenen dosyalar (kaynak köküne göre).
EXPECTED_EXECUTABLES = frozenset({
    "yaver",
    "kur.sh",
    "kaldir.sh",
    "install.sh",
    "uninstall.sh",
    "tools/tam_regresyon.sh",
    "tools/yaver-bilgisayar-denetimi",
    "tools/mk1/ikili/x86_64/yk-onay",  # MK v1 onay penceresi
    "tools/mk1/ikili/x86_64/yk-cekirdek",  # MK v1 çekirdeği; kaynağıyla eşleşmesi test_mk1_packaged_binary_dec30 ile denetlenir
    "src/yaver_linux/_native/x86_64/libyaver_core.so",
    "tools/prepare_release.py",
    "tools/yaver_release_pipeline.py",
})

# Görsellerin bulunabileceği onaylı dizinler (ekran görüntüleri yalnız docs/screenshots).
ALLOWED_IMAGE_DIRS = ("docs/screenshots/", "assets/", "src/yaver_linux/assets/", "yaver_linux/assets/")
IMAGE_SUFFIXES = (".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp")

# Sentetik/örnek ev dizini kullanıcıları (test ve belgelerde izinli).
DEFAULT_ALLOWED_HOME_USERS = frozenset({
    "testuser", "test", "user", "username", "kullanici", "kullanıcı", "example", "ornek",
    "örnek", "demo", "runner", "builder", "nobody", "alice", "bob", "deneme", "yaver",
    "dummy", "secretuser", "person", "owner", "testowner", "kisi", "kişi", "fixture", "gizli_kullanici",
    "jarvis",  # providers/sandbox.py: bwrap içindeki sanal HOME (tmpfs), kişisel yol değil
})

FORBIDDEN_DIR_PARTS = {
    ".dev": "Geliştirme kanıt dizini (.dev/)",
    ".runtime": "Kullanıcı çalışma verisi (.runtime/)",
    ".models": "Yerel model dizini (.models/)",
    ".tools": "Yerel araç ikilileri (.tools/)",
    ".venv": "Sanal ortam (.venv/)",
    ".playwright-browsers": "Playwright tarayıcı önbelleği",
    "__pycache__": "Derlenmiş Python önbelleği",
    ".pytest_cache": "Test önbelleği",
}
DB_SUFFIXES = (
    ".sqlite", ".sqlite3", ".db", ".sqlite-wal", ".sqlite-shm", ".sqlite3-wal", ".sqlite3-shm",
    ".db-wal", ".db-shm", ".cookies",
)
DB_NAMES = frozenset({"cookies", "cookies.txt", "cookies.sqlite", "login data", "web data"})
KEY_SUFFIXES = (".key", ".p12", ".pfx", ".jks", ".hmac_key", ".keystore", ".gpg", ".kdbx")
LOG_TEMP_SUFFIXES = (".log", ".tmp", ".temp", ".swp", ".swo", ".bak", ".orig", ".rej", ".part", ".pyc", ".pyo", "~")
LOG_TEMP_NAMES = frozenset({".ds_store", "nohup.out", "thumbs.db", ".env"})

SECRET_PATTERNS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("Anthropic/OpenAI API anahtarı (sk-)", re.compile(r"\bsk-(?:ant-|proj-|svcacct-)?[A-Za-z0-9_\-]{20,}")),
    ("GitHub erişim belirteci (ghp_/gho_/ghs_/ghu_/ghr_)", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{30,}")),
    ("GitHub ince taneli belirteç (github_pat_)", re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}")),
    ("Google API anahtarı (AIza)", re.compile(r"\bAIza[0-9A-Za-z_\-]{30,}")),
    ("Slack belirteci (xox?-)", re.compile(r"\bxox[abposr]-[A-Za-z0-9\-]{10,}")),
    ("AWS erişim anahtarı (AKIA)", re.compile(r"\bAKIA[0-9A-Z]{16}\b")),
    ("Özel anahtar başlığı", re.compile(r"-----BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY(?: BLOCK)?-----")),
)
BEGIN_BLOCK_RE = re.compile(r"-----BEGIN ([A-Z0-9 ]+)-----")
BENIGN_BEGIN_BLOCKS = frozenset({"PUBLIC KEY", "CERTIFICATE", "PGP PUBLIC KEY BLOCK", "PGP SIGNATURE", "SSH SIGNATURE"})
HOME_RE = re.compile(r"/home/([\w.\-]+)")
PLACEHOLDER_HINTS = (
    "example", "xxxx", "dummy", "fake", "placeholder", "redacted", "sahte", "ornek", "örnek", "your",
    "test", "secret", "1234567890", "123456", "abcdef",  # sıralı/sözcüklü sentetik test değerleri
)
PEM_BODY_RE = re.compile(r"^[A-Za-z0-9+/=]{40,}$")
INLINE_ALLOW_MARKER = "audit-distribution: allow"
MAX_TEXT_BYTES = 4 * 1024 * 1024

SEVERITY_ORDER = {"yüksek": 3, "orta": 2, "düşük": 1, "bilgi": 0}


@dataclass
class Entry:
    """Denetlenen tek dosya (kaynak köküne göre POSIX yolu)."""

    path: str
    mode: int
    read: Callable[[], bytes]
    is_symlink: bool = False
    link_target: str = ""


@dataclass
class Finding:
    source: str
    category: str
    severity: str
    path: str
    message_tr: str
    line: int = 0
    detail: str = ""


@dataclass
class Report:
    sources: list[str] = field(default_factory=list)
    files_scanned: dict[str, int] = field(default_factory=dict)
    findings: list[Finding] = field(default_factory=list)
    checks: dict[str, str] = field(default_factory=dict)

    def add(self, *args, **kwargs) -> None:
        self.findings.append(Finding(*args, **kwargs))

    @property
    def failing(self) -> list[Finding]:
        return [f for f in self.findings if f.severity != "bilgi"]

    def to_dict(self) -> dict:
        by_cat: dict[str, int] = {}
        for f in self.findings:
            by_cat[f.category] = by_cat.get(f.category, 0) + 1
        return {
            "tool": "audit_distribution",
            "sources": self.sources,
            "files_scanned": self.files_scanned,
            "summary": {
                "total_findings": len(self.findings),
                "failing_findings": len(self.failing),
                "by_category": dict(sorted(by_cat.items())),
            },
            "checks": self.checks,
            "findings": [asdict(f) for f in self.findings],
            "ok": not self.failing,
        }


def _mask(value: str) -> str:
    value = value.strip()
    return (value[:6] + "…" + f"({len(value)} karakter)") if len(value) > 6 else "…"


def _is_placeholder(token: str) -> bool:
    low = token.lower()
    if any(h in low for h in PLACEHOLDER_HINTS):
        return True
    body = re.sub(r"^(sk-(ant-|proj-|svcacct-)?|gh[pousr]_|github_pat_|AIza|xox[abposr]-|AKIA)", "", token)
    return len(set(body.lower())) < 8  # "sk-aaaaaaaa…", "ghp_000…" gibi düşük çeşitlilik


def _is_text(data: bytes) -> bool:
    return b"\x00" not in data[:8192]


# --------------------------------------------------------------------------- kaynaklar
def iter_git_entries(repo: Path) -> Iterator[Entry]:
    out = subprocess.run(
        ["git", "-C", str(repo), "ls-files", "-s", "-z"],
        capture_output=True, check=True,
    ).stdout.decode("utf-8", "surrogateescape")
    for rec in out.split("\0"):
        if not rec:
            continue
        meta, _, path = rec.partition("\t")
        git_mode = meta.split()[0]
        full = repo / path
        if git_mode == "120000":
            yield Entry(path, 0o777, lambda: b"", True, os.readlink(full) if full.is_symlink() else "")
            continue
        if not full.is_file():
            continue  # çalışma ağacında silinmiş
        fs_mode = full.stat().st_mode
        mode = 0o755 if git_mode == "100755" else 0o644
        mode |= fs_mode & 0o022  # çalışma ağacındaki grup/herkes yazma bitleri de denetlenir
        yield Entry(path, mode, (lambda p=full: p.read_bytes()))


def _strip_sdist_prefix(name: str) -> str:
    parts = PurePosixPath(name).parts
    return "/".join(parts[1:]) if len(parts) > 1 else name


def iter_sdist_entries(path: Path, report: Report) -> Iterator[Entry]:
    tf = tarfile.open(path, "r:*")
    for m in tf.getmembers():
        if m.isdir():
            continue
        rel = _strip_sdist_prefix(m.name)
        if m.name.startswith("/") or ".." in PurePosixPath(m.name).parts:
            report.add("sdist", "arsiv_guvenligi", "yüksek", m.name, "Arşivde mutlak veya üst dizine taşan yol var.")
            continue
        if m.issym() or m.islnk():
            yield Entry(rel, m.mode, lambda: b"", True, m.linkname)
            continue
        if m.isdev() or m.isfifo():
            report.add("sdist", "arsiv_guvenligi", "yüksek", rel, "Arşivde aygıt/FIFO düğümü var.")
            continue

        def _reader(member=m) -> bytes:
            fh = tf.extractfile(member)
            return fh.read() if fh is not None else b""

        yield Entry(rel, m.mode, _reader)


def iter_wheel_entries(path: Path, report: Report) -> Iterator[Entry]:
    zf = zipfile.ZipFile(path)
    for info in zf.infolist():
        if info.is_dir():
            continue
        name = info.filename
        if name.startswith("/") or ".." in PurePosixPath(name).parts:
            report.add("wheel", "arsiv_guvenligi", "yüksek", name, "Wheel içinde mutlak veya üst dizine taşan yol var.")
            continue
        mode = (info.external_attr >> 16) & 0o7777 or 0o644
        is_link = stat.S_ISLNK(info.external_attr >> 16)
        yield Entry(name, mode, (lambda n=name: zf.read(n)), is_link)


# --------------------------------------------------------------------------- denetimler
def _image_allowed(path: str) -> bool:
    return any(path.startswith(d) for d in ALLOWED_IMAGE_DIRS)


def check_entry(source: str, e: Entry, report: Report, allowed_home: frozenset[str]) -> None:
    path = e.path
    p = PurePosixPath(path)
    name_low = p.name.lower()

    if e.is_symlink:
        report.add(source, "sembolik_baglanti", "orta", path, f"Dağıtımda sembolik bağlantı var (→ {e.link_target or '?'}).")
        return

    for part in p.parts[:-1]:
        if part in FORBIDDEN_DIR_PARTS:
            report.add(source, "yasak_dizin", "yüksek", path, f"{FORBIDDEN_DIR_PARTS[part]} dağıtıma girmemeli.")
            break

    if name_low.endswith(DB_SUFFIXES) or name_low in DB_NAMES:
        report.add(source, "veritabani_cerez", "yüksek", path, "Veritabanı/çerez dosyası dağıtıma girmemeli.")
    if name_low.endswith(KEY_SUFFIXES):
        report.add(source, "imza_anahtari", "yüksek", path, "Özel anahtar/anahtar deposu biçiminde dosya dağıtımda.")
    if name_low.endswith(LOG_TEMP_SUFFIXES) or name_low in LOG_TEMP_NAMES or (
        name_low.startswith(".env.") and name_low not in (".env.example", ".env.sample")
    ):
        report.add(source, "log_gecici", "orta", path, "Log, geçici veya ortam (.env) dosyası dağıtımda.")
    if name_low.endswith(IMAGE_SUFFIXES) and not _image_allowed(path):
        report.add(source, "ekran_goruntusu", "orta", path,
                   "Görsel onaylı dizinler dışında (ekran görüntüleri yalnız docs/screenshots/ altında olmalı).")

    if e.mode & 0o002:
        report.add(source, "izin", "yüksek", path, f"Herkesçe yazılabilir dosya (mod {e.mode & 0o7777:o}).")
    if e.mode & (stat.S_ISUID | stat.S_ISGID):
        report.add(source, "izin", "yüksek", path, f"setuid/setgid biti var (mod {e.mode & 0o7777:o}).")
    if e.mode & 0o111 and source in ("git", "sdist") and path not in EXPECTED_EXECUTABLES:
        report.add(source, "izin", "düşük", path, "Beklenen listede olmayan yürütülebilir dosya.")
    if (
        e.mode & 0o111
        and source == "wheel"
        and ".data/scripts/" not in path
        and not fnmatch.fnmatch(path, "yaver_linux/_native/*/*.so")
    ):
        report.add(source, "izin", "düşük", path, "Wheel içinde yürütülebilir bit taşıyan dosya.")

    try:
        data = e.read()
    except Exception as exc:  # pragma: no cover - bozuk arşiv
        report.add(source, "okuma_hatasi", "orta", path, f"Dosya okunamadı: {exc}")
        return

    if p.name in APPROVED_LOGO_SHA256:
        parent = str(p.parent)
        if parent in LOGO_DIRS_SOURCE or parent in LOGO_DIRS_WHEEL:
            digest = hashlib.sha256(data).hexdigest()
            key = f"logo:{source}:{path}"
            if digest != APPROVED_LOGO_SHA256[p.name]:
                report.add(source, "logo", "yüksek", path,
                           "Logo onaylı SHA-256 özetiyle eşleşmiyor.", detail=digest)
                report.checks[key] = "uyumsuz"
            else:
                report.checks[key] = "onaylı"

    if name_low.endswith(".pem") and b"PRIVATE KEY" in data:
        report.add(source, "imza_anahtari", "yüksek", path, "PEM dosyası özel anahtar içeriyor.")

    if not data or len(data) > MAX_TEXT_BYTES or not _is_text(data):
        return
    text = data.decode("utf-8", "replace")
    lines = text.splitlines()
    for lineno, line in enumerate(lines, 1):
        if INLINE_ALLOW_MARKER in line:
            continue
        for label, rx in SECRET_PATTERNS:
            for m in rx.finditer(line):
                tok = m.group(0)
                if label == "Özel anahtar başlığı":
                    # Gerçek anahtar malzemesi: başlığı izleyen satırlarda uzun base64 gövde.
                    rest = [ln.strip() for ln in lines[lineno: lineno + 3]]
                    inline = [seg.strip() for seg in line[m.end():].replace("\\n", "\n").split("\n")[1:3]]
                    if any(PEM_BODY_RE.fullmatch(x) for x in rest + inline):
                        report.add(source, "sir_kalibi", "yüksek", path, "Özel anahtar malzemesi bulundu.",
                                   line=lineno, detail=_mask(tok))
                    else:
                        _count(report, "sir_kalibi:yalniz_baslik_atlandi")
                    continue
                if _is_placeholder(tok):
                    _count(report, "sir_kalibi:sentetik_atlandi")
                    continue
                report.add(source, "sir_kalibi", "yüksek", path, f"{label} kalıbı bulundu.", line=lineno, detail=_mask(tok))
        for m in BEGIN_BLOCK_RE.finditer(line):
            kind = m.group(1).strip()
            if "PRIVATE KEY" in kind or kind in BENIGN_BEGIN_BLOCKS:
                continue
            report.add(source, "sir_kalibi", "orta", path, f"'-----BEGIN {kind}-----' bloğu bulundu.", line=lineno)
        for m in HOME_RE.finditer(line):
            user = m.group(1)
            if user.strip(".") == "" or user.lower() in allowed_home or len(user) <= 2:
                _count(report, "kisisel_yol:sentetik_atlandi")
                continue
            report.add(source, "kisisel_yol", "yüksek", path, "Kişisel /home/<kullanıcı> yolu bulundu.",
                       line=lineno, detail=f"/home/{user[:2]}…")


def _count(report: Report, key: str) -> None:
    report.checks[key] = str(int(report.checks.get(key, "0")) + 1)


def check_required_files(source: str, paths: set[str], report: Report) -> None:
    if source == "wheel":
        lic = any(re.search(r"\.dist-info/(licenses/)?LICENSE", p) for p in paths)
        tpn = any(re.search(r"\.dist-info/(licenses/)?THIRD_PARTY_NOTICES", p) for p in paths)
    else:
        lic = "LICENSE" in paths or any(re.fullmatch(r"LICEN[CS]E(\.\w+)?", p) for p in paths)
        tpn = any(re.fullmatch(r"THIRD_PARTY_NOTICES(\.\w+)?", p) for p in paths)
    report.checks[f"license:{source}"] = "var" if lic else "yok"
    report.checks[f"third_party_notices:{source}"] = "var" if tpn else "yok"
    if not lic:
        report.add(source, "lisans", "yüksek", "LICENSE", "LICENSE dosyası dağıtımda yok.")
    if not tpn:
        report.add(source, "lisans", "yüksek", "THIRD_PARTY_NOTICES.md", "THIRD_PARTY_NOTICES dosyası dağıtımda yok.")

    dirs = LOGO_DIRS_WHEEL if source == "wheel" else LOGO_DIRS_SOURCE
    for d in dirs:
        for logo in APPROVED_LOGO_SHA256:
            if f"{d}/{logo}" not in paths:
                report.add(source, "logo", "orta", f"{d}/{logo}", "Onaylı logo bu dağıtımda yok (izlenmiyor/paketlenmemiş).")


def _check_rust_core_digest(source: str, entries_bytes: dict[str, bytes], report: Report) -> None:
    if source not in ("git", "sdist"):
        return
    kaynak_paths = [p for p in entries_bytes if fnmatch.fnmatch(p, "src/yaver_linux/_native/*/KAYNAK")]
    rust_files = [
        p for p in entries_bytes
        if p in ("rust/yaver_core/Cargo.toml", "rust/yaver_core/Cargo.lock")
        or (p.startswith("rust/yaver_core/src/") and p.endswith(".rs"))
    ]
    if not kaynak_paths or not rust_files:
        return
    h = hashlib.sha256()
    prefix = "rust/yaver_core/"
    for p in sorted(rust_files, key=lambda x: x[len(prefix):]):
        rel = p[len(prefix):]
        h.update(rel.encode("utf-8") + b"\0" + hashlib.sha256(entries_bytes[p]).digest())
    digest = h.hexdigest()
    for kp in kaynak_paths:
        recorded = entries_bytes[kp].decode("ascii", errors="replace").strip()
        if recorded != digest:
            report.add(
                source,
                "surum",
                "yüksek",
                kp,
                "Rust çekirdek KAYNAK özeti kaynak dosyalarla eşleşmiyor (tools/build_rust_core.py ile yeniden derleyin).",
            )
            report.checks[f"rust_core_digest:{source}"] = "uyumsuz"
        else:
            report.checks[f"rust_core_digest:{source}"] = "uyumlu"


# --------------------------------------------------------------------------- sürüm & SBOM
def _req_name(spec: str) -> str:
    return re.split(r"[\s<>=!~\[;(]", spec.strip(), maxsplit=1)[0].lower().replace("_", "-")


def _read_pyproject(repo: Path) -> dict:
    try:
        import tomllib
    except ModuleNotFoundError:  # pragma: no cover
        return {}
    pp = repo / "pyproject.toml"
    return tomllib.loads(pp.read_text(encoding="utf-8")) if pp.is_file() else {}


def check_versions_and_sbom(repo: Path, report: Report, archive_meta: dict[str, dict]) -> None:
    pyproject = _read_pyproject(repo)
    project = pyproject.get("project", {}) if isinstance(pyproject, dict) else {}
    pp_version = str(project.get("version") or "")
    init_py = repo / "src" / "yaver_linux" / "__init__.py"
    init_ver = ""
    if init_py.is_file():
        m = re.search(r'__version__\s*=\s*["\']([^"\']+)["\']', init_py.read_text(encoding="utf-8"))
        init_ver = m.group(1) if m else ""
    if "version" in (project.get("dynamic") or []):
        pp_version = pp_version or init_ver
    report.checks["version:pyproject"] = pp_version or "?"
    report.checks["version:__init__"] = init_ver or "?"
    if pp_version and init_ver and pp_version != init_ver:
        report.add("depo", "surum", "yüksek", "pyproject.toml", f"pyproject sürümü ({pp_version}) ile __version__ ({init_ver}) farklı.")
    for src, meta in archive_meta.items():
        v = meta.get("version", "")
        report.checks[f"version:{src}"] = v or "?"
        if v and init_ver and v != init_ver:
            report.add(src, "surum", "yüksek", meta.get("file", ""), f"Arşiv sürümü ({v}) kaynak sürümüyle ({init_ver}) farklı.")

    runtime_deps = {_req_name(d) for d in (project.get("dependencies") or [])}
    report.checks["sbom:pyproject_runtime_deps"] = str(len(runtime_deps))

    sbom_names: set[str] | None = None
    prep = repo / "tools" / "prepare_release.py"
    if prep.is_file():
        try:
            for p in (str(repo / "src"), str(repo / "tools")):
                if p not in sys.path:
                    sys.path.insert(0, p)
            from prepare_release import build_cyclonedx_sbom  # type: ignore

            sbom = build_cyclonedx_sbom(init_ver or pp_version or "0.0.0", repo)
            sbom_names = {str(c.get("name") or "").lower().replace("_", "-") for c in sbom.get("components", [])}
            report.checks["sbom:generator"] = "tools/prepare_release.py (CycloneDX)"
            report.checks["sbom:components"] = str(len(sbom_names))
            if sbom.get("bomFormat") != "CycloneDX":
                report.add("depo", "sbom", "orta", "tools/prepare_release.py", "SBOM CycloneDX biçiminde değil.")
            sbom_text = json.dumps(sbom, ensure_ascii=False)
            if HOME_RE.search(sbom_text):
                report.add("depo", "sbom", "yüksek", "tools/prepare_release.py", "Üretilen SBOM /home/ yolu içeriyor.")
        except Exception as exc:
            report.add("depo", "sbom", "orta", "tools/prepare_release.py", f"SBOM üretimi denetlenemedi: {exc}")
    else:
        report.add("depo", "sbom", "orta", "tools/prepare_release.py", "SBOM üretici bulunamadı.")

    release_yml = repo / ".github" / "workflows" / "release.yml"
    if release_yml.is_file():
        txt = release_yml.read_text(encoding="utf-8")
        report.checks["sbom:release.yml"] = "var" if ("prepare_release.py" in txt or "CycloneDX" in txt) else "yok"
        if report.checks["sbom:release.yml"] == "yok":
            report.add("depo", "sbom", "orta", ".github/workflows/release.yml", "Sürüm iş akışında SBOM adımı yok.")

    if sbom_names is not None:
        missing = sorted(runtime_deps - sbom_names)
        if missing:
            report.add("depo", "sbom", "orta", "pyproject.toml",
                       "Çalışma bağımlılıkları SBOM'da yok: " + ", ".join(missing))
        for src, meta in archive_meta.items():
            req = {_req_name(r) for r in meta.get("requires", []) if "extra ==" not in r}
            miss = sorted(req - sbom_names)
            if miss:
                report.add(src, "sbom", "orta", meta.get("file", ""), "Paket bağımlılıkları SBOM'da yok: " + ", ".join(miss))
            extra_rt = sorted(req - runtime_deps) if runtime_deps else []
            if extra_rt:
                report.add(src, "surum", "düşük", meta.get("file", ""),
                           "Paket meta verisindeki bağımlılıklar pyproject'tekinden farklı: " + ", ".join(extra_rt))


def _parse_core_metadata(raw: bytes) -> dict:
    text = raw.decode("utf-8", "replace")
    head = text.split("\n\n", 1)[0]
    version = ""
    requires: list[str] = []
    for line in head.splitlines():
        if line.startswith("Version:"):
            version = line.split(":", 1)[1].strip()
        elif line.startswith("Requires-Dist:"):
            requires.append(line.split(":", 1)[1].strip())
    return {"version": version, "requires": requires}


# --------------------------------------------------------------------------- ana akış
def audit(
    *,
    repo: Path = REPO_ROOT,
    use_git: bool = False,
    sdists: Iterable[Path] = (),
    wheels: Iterable[Path] = (),
    allowed_home: Iterable[str] = (),
) -> Report:
    report = Report()
    allow = frozenset(DEFAULT_ALLOWED_HOME_USERS | {u.lower() for u in allowed_home})
    archive_meta: dict[str, dict] = {}

    def _run(source: str, entries: Iterable[Entry]) -> set[str]:
        seen: set[str] = set()
        rust_bytes: dict[str, bytes] = {}
        for e in entries:
            seen.add(e.path)
            check_entry(source, e, report, allow)
            if source in ("git", "sdist") and (
                e.path.startswith("rust/yaver_core/") or fnmatch.fnmatch(e.path, "src/yaver_linux/_native/*/KAYNAK")
            ):
                try:
                    rust_bytes[e.path] = e.read()
                except Exception:
                    pass
            if source == "sdist" and e.path == "PKG-INFO":
                archive_meta.setdefault("sdist", {}).update(_parse_core_metadata(e.read()))
            if source == "wheel" and re.fullmatch(r"[^/]+\.dist-info/METADATA", e.path):
                archive_meta.setdefault("wheel", {}).update(_parse_core_metadata(e.read()))
        report.files_scanned[source] = report.files_scanned.get(source, 0) + len(seen)
        check_required_files(source, seen, report)
        _check_rust_core_digest(source, rust_bytes, report)
        return seen

    if use_git:
        report.sources.append(f"git ls-files ({repo.name})")
        _run("git", iter_git_entries(repo))
    for s in sdists:
        report.sources.append(f"sdist:{Path(s).name}")
        archive_meta.setdefault("sdist", {})["file"] = Path(s).name
        _run("sdist", iter_sdist_entries(Path(s), report))
    for w in wheels:
        report.sources.append(f"wheel:{Path(w).name}")
        archive_meta.setdefault("wheel", {})["file"] = Path(w).name
        _run("wheel", iter_wheel_entries(Path(w), report))
    check_versions_and_sbom(repo, report, archive_meta)
    report.findings.sort(key=lambda f: (-SEVERITY_ORDER.get(f.severity, 0), f.source, f.category, f.path, f.line))
    return report


CATEGORY_LABELS_TR = {
    "sir_kalibi": "Sır/belirteç kalıbı",
    "kisisel_yol": "Kişisel /home yolu",
    "veritabani_cerez": "Veritabanı/çerez",
    "yasak_dizin": "Yasak dizin",
    "ekran_goruntusu": "Ekran görüntüsü/görsel",
    "imza_anahtari": "İmzalama anahtarı",
    "log_gecici": "Log/geçici dosya",
    "izin": "Dosya izni",
    "logo": "Logo özeti",
    "lisans": "Lisans dosyaları",
    "sbom": "SBOM tutarlılığı",
    "surum": "Sürüm tutarlılığı",
    "sembolik_baglanti": "Sembolik bağlantı",
    "arsiv_guvenligi": "Arşiv güvenliği",
    "okuma_hatasi": "Okuma hatası",
}


def summary_tr(report: Report, *, limit: int = 40) -> str:
    d = report.to_dict()
    lines = ["Yaver Linux dağıtım güvenlik denetimi", "=" * 38]
    lines.append("Kaynaklar: " + (", ".join(report.sources) or "yok"))
    lines.append("Taranan dosya: " + ", ".join(f"{k}={v}" for k, v in report.files_scanned.items()))
    if not report.findings:
        lines.append("Sonuç: BULGU YOK — dağıtım denetimden geçti.")
    else:
        lines.append(f"Sonuç: {len(report.failing)} engelleyici bulgu (toplam {len(report.findings)}).")
        for cat, n in d["summary"]["by_category"].items():
            lines.append(f"  - {CATEGORY_LABELS_TR.get(cat, cat)}: {n}")
        lines.append("Bulgular:")
        for f in report.findings[:limit]:
            loc = f"{f.path}:{f.line}" if f.line else f.path
            extra = f" [{f.detail}]" if f.detail else ""
            lines.append(f"  [{f.severity}] ({f.source}) {loc} — {f.message_tr}{extra}")
        if len(report.findings) > limit:
            lines.append(f"  … {len(report.findings) - limit} bulgu daha (tamamı JSON çıktısında).")
    checks = ", ".join(f"{k}={v}" for k, v in sorted(report.checks.items()) if not k.startswith("logo:"))
    logos = [f"{k[5:]}={v}" for k, v in sorted(report.checks.items()) if k.startswith("logo:")]
    lines.append("Denetimler: " + checks)
    if logos:
        lines.append("Logolar: " + ", ".join(logos))
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Yaver Linux dağıtım güvenlik denetimi (sdist/wheel/git).")
    ap.add_argument("--repo", type=Path, default=REPO_ROOT, help="Depo kökü (varsayılan: bu depo)")
    ap.add_argument("--git", action="store_true", help="git ls-files listesini tara")
    ap.add_argument("--sdist", type=Path, action="append", default=[], help="Taranacak sdist (.tar.gz)")
    ap.add_argument("--wheel", type=Path, action="append", default=[], help="Taranacak wheel (.whl)")
    ap.add_argument("--allow-home-user", action="append", default=[], help="İzinli sentetik /home/<ad>")
    ap.add_argument("--json", dest="json_out", default="", help="JSON çıktı dosyası ('-' = stdout)")
    ap.add_argument("--limit", type=int, default=40, help="Özette gösterilecek en çok bulgu")
    args = ap.parse_args(argv)
    if not (args.git or args.sdist or args.wheel):
        ap.error("En az bir kaynak verin: --git, --sdist veya --wheel")
    for p in [*args.sdist, *args.wheel]:
        if not p.is_file():
            print(f"HATA: arşiv bulunamadı: {p}", file=sys.stderr)
            return 2
    report = audit(repo=args.repo.resolve(), use_git=args.git, sdists=args.sdist, wheels=args.wheel,
                   allowed_home=args.allow_home_user)
    payload = json.dumps(report.to_dict(), ensure_ascii=False, indent=2)
    if args.json_out == "-":
        print(payload)
        print(summary_tr(report, limit=args.limit), file=sys.stderr)
    else:
        if args.json_out:
            Path(args.json_out).write_text(payload + "\n", encoding="utf-8")
        print(summary_tr(report, limit=args.limit))
    return 1 if report.failing else 0


if __name__ == "__main__":
    sys.exit(main())
