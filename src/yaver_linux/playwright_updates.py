"""Versioned Playwright driver overlays. The Python environment and Chromium stay in place."""
from __future__ import annotations

import hashlib
import importlib.metadata as metadata
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlparse
from urllib.request import urlopen

from .computer_use import DesktopInputLease, PROJECT

ROOT = PROJECT / ".tools" / "playwright"
# Stable releases only: Yaver never activates a pre-release driver on its own.
VERSION_RE = re.compile(r"\d+\.\d+\.\d+")
REVISION_RE = re.compile(r"\d{3,6}")
PYPI_HOST = "files.pythonhosted.org"


def wheel_name(version):
    return f"playwright-{version}-py3-none-manylinux1_x86_64.whl"


def _version_key(version):
    return tuple(int(part) for part in version.split("."))


def tree_digest(site):
    total = hashlib.sha256()
    if site.is_symlink() or not site.is_dir():
        raise ValueError("Playwright sürüm dizini doğrulanamadı.")
    for path in sorted(site.rglob("*")):
        info = path.lstat()
        if path.is_symlink() or info.st_uid != os.getuid() or info.st_mode & 0o022:
            raise ValueError("Playwright sürüm dizininde güvenilmeyen dosya var.")
        if path.is_dir():
            continue
        if not stat.S_ISREG(info.st_mode):
            raise ValueError("Playwright sürüm dizininde beklenmeyen dosya türü var.")
        total.update(path.relative_to(site).as_posix().encode() + b"\0")
        total.update(str(info.st_mode & 0o777).encode() + b"\0")
        with path.open("rb") as stream:
            total.update(hashlib.file_digest(stream, "sha256").digest())
    return total.hexdigest()


def _selector(root):
    marker = root / "current.json"
    if not marker.exists():
        return None
    if root.is_symlink() or marker.is_symlink() or marker.stat().st_mode & 0o022:
        raise ValueError("Playwright sürüm seçicisi doğrulanamadı.")
    row = json.loads(marker.read_text())
    version, location = str(row.get("version") or ""), str(row.get("location") or "")
    if not VERSION_RE.fullmatch(version) or location not in {f"release-{version}", f"backup-{version}"}:
        raise ValueError("Playwright sürüm seçimi yönetilen düzenin dışında.")
    browsers = row.get("browsers")
    if browsers is not None and not (isinstance(browsers, str) and re.fullmatch(r"browsers-\d{3,6}", browsers)):
        raise ValueError("Playwright tarayıcı seçimi yönetilen düzenin dışında.")
    return row


def read_active(root=ROOT):
    row = _selector(root)
    if row is None:
        return None, metadata.version("playwright")
    site = root / row["location"]
    if tree_digest(site) != row.get("sha256"):
        raise ValueError("Playwright etkin dizin özeti eşleşmedi.")
    return site, row["version"]


def active_browsers(root=ROOT, *, verify=False):
    """The Chromium folder paired with the active driver, or None for the project's own folder.

    The full digest is compared at activation and startup verification (``verify=True``); the launch path
    only checks the layout, since hashing ~700 MB on every browser start would cost seconds.
    """
    row = _selector(root)
    if row is None or not row.get("browsers"):
        return None
    folder = root / row["browsers"]
    if folder.is_symlink() or not folder.is_dir():
        raise ValueError("Playwright tarayıcı klasörü bulunamadı.")
    if verify and tree_digest(folder) != row.get("browsers_sha256"):
        raise ValueError("Playwright tarayıcı dosyaları değişmiş.")
    return folder


def browser_manifest(site=None):
    package = (site / "playwright") if site else metadata.distribution("playwright").locate_file("playwright")
    return json.loads((package / "driver/package/browsers.json").read_text())["browsers"]


def baseline_site():
    dist = metadata.distribution("playwright")
    site = Path(dist.locate_file("")).resolve()
    expected = (PROJECT / ".venv").resolve()
    if not VERSION_RE.fullmatch(dist.version) or not site.is_relative_to(expected) or not (site / "playwright").is_dir():
        raise ValueError("Bu Playwright kurulumu Yaver tarafından yönetilebilen temel sürüm değil.")
    return site


def baseline():
    """(site, version, browsers.json) of the project environment; never modified by the updater."""
    site = baseline_site()
    return site, metadata.version("playwright"), browser_manifest()


def latest_release(requester=None):
    """Newest stable Linux wheel from the official PyPI record, with its published SHA-256."""
    from .component_updates import fetch
    payload = json.loads((requester or fetch)("https://pypi.org/pypi/playwright/json"))
    stable = sorted((v for v in payload.get("releases", {}) if VERSION_RE.fullmatch(v)), key=_version_key)
    if not stable:
        raise ValueError("PyPI kaydında kararlı Playwright sürümü yok.")
    version = stable[-1]
    entry = next((item for item in payload["releases"][version] if item.get("filename") == wheel_name(version)), {})
    url = str(entry.get("url") or "")
    sha = str((entry.get("digests") or {}).get("sha256") or "")
    if (entry.get("yanked") or not re.fullmatch(r"[0-9a-f]{64}", sha) or not 0 < int(entry.get("size") or 0) < 120_000_000
            or urlparse(url).scheme != "https" or urlparse(url).hostname != PYPI_HOST):
        raise ValueError("Playwright paket kaydı resmî kaynakla doğrulanamadı.")
    return {"version": version, "filename": wheel_name(version), "url": url, "sha256": sha, "size": int(entry["size"])}


def _download(entry, dest):
    with urlopen(entry["url"], timeout=30) as response:
        if urlparse(response.geturl()).hostname != PYPI_HOST:
            raise ValueError("Playwright son indirme kaynağı doğrulanamadı.")
        data = response.read(entry["size"] + 1)
    if len(data) != entry["size"] or hashlib.sha256(data).hexdigest() != entry["sha256"]:
        raise ValueError("Playwright dosya bütünlüğü doğrulanamadı.")
    dest.write_bytes(data)


def _install_site(wheel, target):
    try:
        subprocess.run([sys.executable, "-m", "pip", "--isolated", "install", "--disable-pip-version-check",
                        "--no-index", "--no-deps", "--no-compile", "--target", target, wheel],
                       check=True, capture_output=True, timeout=90)
    except subprocess.SubprocessError as exc:
        raise ValueError("Playwright paketi yalıtılmış dizine kurulamadı.") from exc


def _install_browsers(site, target):
    """The candidate's own driver downloads exactly the browsers its browsers.json names (Playwright CDN, HTTPS).

    Upstream publishes no per-archive checksum; integrity rests on TLS, the driver's own revision pinning and
    the startup probe. The result is digested here so later tampering is detected.
    """
    env = {"HOME": str(target.parent), "PATH": "/usr/bin", "LANG": "C.UTF-8", "PYTHONPATH": str(site),
           "PYTHONDONTWRITEBYTECODE": "1", "PLAYWRIGHT_BROWSERS_PATH": str(target)}
    try:
        subprocess.run([sys.executable, "-m", "playwright", "install", "chromium", "chromium-headless-shell", "ffmpeg"],
                       check=True, capture_output=True, timeout=900, env=env, cwd=str(target.parent))
    except subprocess.SubprocessError as exc:
        raise ValueError("Eşleşen Chromium indirilemedi veya kurulamadı.") from exc


def probe(site=None, browsers=None):
    """Offline fixture with real DOM, rendering, text and the production URL guard."""
    browsers = Path(browsers or PROJECT / ".playwright-browsers").resolve()
    source = Path(__file__).resolve().parents[1]
    with tempfile.TemporaryDirectory(prefix="jarvis-playwright-probe-") as temporary:
        overlay = Path(temporary) / "candidate"
        overlay_args = ["--ro-bind", str(site), str(overlay)] if site else []
        env = {"HOME": temporary, "XDG_CACHE_HOME": temporary, "PATH": "/usr/bin",
               "PYTHONPATH": os.pathsep.join([str(overlay), str(source)] if site else [str(source)]),
               "PLAYWRIGHT_BROWSERS_PATH": str(browsers), "PYTHONDONTWRITEBYTECODE": "1",
               "PYTHONPYCACHEPREFIX": str(Path(temporary) / "bytecode"),
               "LANG": "C.UTF-8"}
        args = ["/usr/bin/bwrap", "--die-with-parent", "--unshare-net", "--ro-bind", "/", "/",
                "--dev", "/dev", "--proc", "/proc", "--tmpfs", "/tmp", "--bind", temporary, temporary,
                *overlay_args, "--", sys.executable, "-m", "yaver_linux.playwright_updates", "--probe"]
        start = time.monotonic()
        result = subprocess.run(args, cwd=temporary, env=env, capture_output=True, text=True, timeout=15,
                                check=False)
        if result.returncode:
            raise ValueError("Playwright yalıtılmış DOM/güvenlik denetimini geçemedi.")
        data = json.loads(result.stdout)
        data["ms"] = round(1000 * (time.monotonic() - start), 2)
        return data


def _probe_worker():
    import resource
    import psutil
    from playwright.sync_api import sync_playwright
    from .agent.playwright_worker import _url_allowed
    with sync_playwright() as pw, pw.chromium.launch(headless=True, args=["--disable-gpu"]) as browser:
        page = browser.new_page(viewport={"width": 520, "height": 320})
        url = "https://jarvis-fixture.invalid/"
        page.route("**/*", lambda route: route.fulfill(status=200, content_type="text/html; charset=utf-8",
                   body="<meta charset=utf-8><h1>Tarayıcı denetimi</h1><input aria-label='Metin'><button "
                        "onclick='out.textContent=document.querySelector(\"input\").value'>Yaz</button><output id=out></output>")
                   if route.request.url == url else route.abort())
        page.goto(url, timeout=5000)
        text = "Çağrı · ışık · İzmir 🌿"
        page.get_by_label("Metin").fill(text)
        page.get_by_role("button", name="Yaz").click()
        denied = all(not _url_allowed(test, False, check_dns=False)[0] for test in (
            "file:///etc/hosts", "http://127.0.0.1/", "http://169.254.169.254/"))
        if page.locator("output").inner_text() != text or not denied:
            raise ValueError("Tarayıcı DOM, Unicode veya güvenlik sonucu bekleneni vermedi.")
        data = {"version": metadata.version("playwright"), "browser": browser.version,
                "render": hashlib.sha256(page.screenshot()).hexdigest(), "ok": True}
        worker = psutil.Process()
        try:
            data["pss_mib"] = round(sum(p.memory_full_info().pss for p in
                                        [worker, *worker.children(recursive=True)]) / (1024 * 1024), 2)
        except (psutil.Error, AttributeError):
            pass
    usage = [resource.getrusage(who) for who in (resource.RUSAGE_SELF, resource.RUSAGE_CHILDREN)]
    data["cpu_ms"] = round(sum(u.ru_utime + u.ru_stime for u in usage) * 1000, 2)
    print(json.dumps(data))


def _revision(browsers, name="chromium"):
    rev = str(next((b.get("revision") for b in browsers if b.get("name") == name), ""))
    if not REVISION_RE.fullmatch(rev):
        raise ValueError("Tarayıcı bildirimi okunamadı.")
    return rev


class PlaywrightUpdates:
    """Versioned driver overlays plus, when a release needs it, the matching Chromium folder.

    Layout under ``root`` (all owned by the user, no symlinks):
      release-<v>/        candidate driver site (pip --target of the official wheel)
      browsers-<rev>/     browsers the candidate driver requires (only when its revision differs)
      backup-<base>/      copy of the project's own driver, used for rollback with the project's browsers
      current.json        selector: version, location, sha256, [browsers, browsers_sha256]
    The project ``.venv`` and ``.playwright-browsers`` are never modified, so rollback cannot lose them.
    """

    def __init__(self, root=ROOT, tester=probe, *, requester=None, downloader=_download, site_installer=_install_site,
                 browser_installer=_install_browsers, baseline=baseline):
        self.root = Path(root)
        self.marker = self.root / "current.json"
        self.journal = self.root / "transaction.json"
        self.tester = tester
        self.requester = requester
        self.downloader = downloader
        self.site_installer = site_installer
        self.browser_installer = browser_installer
        self._baseline = baseline

    # -- discovery and staging -------------------------------------------------------------------------
    def base_version(self):
        return self._baseline()[1]

    def active_version(self):
        site, version = read_active(self.root)
        return version if site is not None else self.base_version()

    def candidate(self):
        return latest_release(self.requester)

    def _manifest(self, version):
        from .component_updates import load_json
        return load_json(self.root / f"manifest-{version}.json", {})

    def prepare(self, entry=None):
        """Download, verify and stage the candidate driver and (if needed) its browsers. Idempotent."""
        from .component_updates import write_file
        if self.root.is_symlink():
            raise ValueError("Playwright kurulum dizini simgesel bağlantı olamaz.")
        self.root.mkdir(mode=0o700, parents=True, exist_ok=True)
        entry = entry or self.candidate()
        version = entry["version"]
        site = self.root / f"release-{version}"
        saved = self._manifest(version)
        if site.exists():
            if saved.get("wheel_sha256") != entry["sha256"] or saved.get("sha256") != tree_digest(site):
                raise ValueError("Playwright aday önbelleği doğrulanamadı.")
        else:
            with tempfile.TemporaryDirectory(prefix=".playwright-stage-", dir=self.root) as tmp:
                wheel = Path(tmp) / entry["filename"]
                self.downloader(entry, wheel)
                candidate = Path(tmp) / "site"
                self.site_installer(wheel, candidate)
                saved = {"version": version, "wheel_sha256": entry["sha256"], "sha256": tree_digest(candidate),
                         "source": entry["url"]}
                write_file(self.root / f"manifest-{version}.json", json.dumps(saved) + "\n")
                candidate.rename(site)
        _, _, base_browsers = self._baseline()
        wanted = browser_manifest(site)
        if _revision(wanted) == _revision(base_browsers) and _revision(wanted, "ffmpeg") == _revision(base_browsers, "ffmpeg"):
            return {"site": site, "version": version, "sha256": saved["sha256"], "browsers": None}
        folder = self.root / f"browsers-{_revision(wanted)}"
        if not folder.exists():
            with tempfile.TemporaryDirectory(prefix=".browsers-stage-", dir=self.root) as tmp:
                staging = Path(tmp) / "browsers"
                staging.mkdir(mode=0o700)
                self.browser_installer(site, staging)
                chrome = staging / f"chromium-{_revision(wanted)}" / "chrome-linux64" / "chrome"
                if not chrome.is_file():
                    raise ValueError("Kurulan tarayıcı adayın istediği Chromium revizyonu değil.")
                staging.rename(folder)
        browsers_sha = tree_digest(folder)
        if saved.get("browsers") != folder.name or saved.get("browsers_sha256") not in (None, browsers_sha):
            if saved.get("browsers_sha256") not in (None, browsers_sha):
                raise ValueError("Önceden hazırlanan Chromium dosyaları değişmiş.")
            saved.update(browsers=folder.name, browsers_sha256=browsers_sha)
            write_file(self.root / f"manifest-{version}.json", json.dumps(saved) + "\n")
        return {"site": site, "version": version, "sha256": saved["sha256"], "browsers": folder,
                "browsers_sha256": browsers_sha}

    # -- comparison ------------------------------------------------------------------------------------
    def compare(self, *, idle=lambda: True, staged=None):
        from .component_updates import PERFORMANCE_METHOD, load_json, paired_benchmark, write_file
        staged = staged or self.prepare()
        base = self.base_version()
        new = staged["version"]
        saved = load_json(self.root / "comparison.json", {})
        if (saved.get("sha256"), saved.get("old"), saved.get("new"), saved.get("method"),
                saved.get("browsers_sha256")) == (staged["sha256"], base, new, PERFORMANCE_METHOD,
                                                   staged.get("browsers_sha256")):
            return saved
        same_browser = staged["browsers"] is None
        expected = {}

        def validate(path, browsers, version, key):
            result = self.tester(path, browsers) if browsers is not None else self.tester(path)
            observed = (result.get("browser"), result.get("render"))
            if result.get("version") != version or not result.get("ok") or not all(observed):
                raise ValueError("Playwright adayı yalıtılmış tarayıcı denetimini geçemedi.")
            # Same browser: pixels must match exactly. New browser: each side must stay self-consistent.
            ref = "shared" if same_browser else key
            if expected.setdefault(ref, observed) != observed:
                raise ValueError("Playwright adayında tarayıcı veya render regresyonu var.")
            return result

        measurements = paired_benchmark(lambda: validate(None, None, base, "old"),
                                        lambda: validate(staged["site"], staged["browsers"], new, "new"), idle=idle)
        report = {"sha256": staged["sha256"], "old": base, "new": new,
                  "browsers_sha256": staged.get("browsers_sha256"),
                  "browser_change": None if same_browser else staged["browsers"].name, **measurements}
        write_file(self.root / "comparison.json", json.dumps(report) + "\n")
        return report

    # -- backup ----------------------------------------------------------------------------------------
    def _backup(self):
        from .component_updates import write_file
        site, version, _ = self._baseline()
        dest = self.root / f"backup-{version}"
        if not dest.exists():
            with tempfile.TemporaryDirectory(prefix=".playwright-backup-", dir=self.root) as folder:
                copy = Path(folder) / "site"
                copy.mkdir(mode=0o700)
                for path in (site / "playwright", site / f"playwright-{version}.dist-info"):
                    shutil.copytree(path, copy / path.name, ignore=shutil.ignore_patterns("__pycache__"))
                result = self.tester(copy)
                if not result.get("ok") or result.get("version") != version:
                    raise ValueError("Playwright geri dönüş kopyası başlatılamadı.")
                info = {"version": version, "location": dest.name, "sha256": tree_digest(copy),
                        "dependencies": "Projenin kendi Chromium klasörü ve mevcut Python ortamı",
                        "restore": "current.json alanında doğrulanan yedek yapı seçilir."}
                write_file(self.root / "backup-manifest.json", json.dumps(info, ensure_ascii=False) + "\n")
                copy.rename(dest)
        return self._verified_backup()

    def _verified_backup(self):
        from .component_updates import load_json
        info = load_json(self.root / "backup-manifest.json", {})
        version = str(info.get("version") or "")
        if (not VERSION_RE.fullmatch(version) or info.get("location") != f"backup-{version}"
                or tree_digest(self.root / info["location"]) != info.get("sha256")):
            raise ValueError("Playwright geri dönüş yedeği doğrulanamadı.")
        return {k: info[k] for k in ("version", "location", "sha256")}

    def backup_summary(self):
        try:
            info = self._verified_backup()
            files = (self.root / info["location"]).rglob("*")
            return {"version": info["version"], "size": sum(path.stat().st_size for path in files if path.is_file())}
        except (OSError, ValueError, KeyError):
            return {}

    # -- activation ------------------------------------------------------------------------------------
    def _check(self, target):
        site = self.root / target["location"]
        browsers = self.root / target["browsers"] if target.get("browsers") else None
        if browsers is not None and tree_digest(browsers) != target.get("browsers_sha256"):
            raise ValueError("Playwright tarayıcı dosyaları doğrulanamadı.")
        test = self.tester(site, browsers) if browsers is not None else self.tester(site)
        if test.get("version") != target["version"] or not test.get("ok"):
            raise ValueError("Etkin Playwright sürümü doğrulanamadı.")
        return test

    def switch(self, *, restore=False, idle, highlights=(), accept_tradeoff=False):
        from .component_updates import performance_policy, write_file
        if not idle():
            raise BlockingIOError("Etkin iş bitene kadar Playwright işlemi bekliyor.")
        staged = None if restore else self.prepare()
        report = self.compare(idle=idle, staged=staged) if not restore else {}
        if not restore:
            performance_policy(report, highlights, accept_tradeoff=accept_tradeoff)
        with DesktopInputLease(wait_seconds=2):
            if not idle():
                raise BlockingIOError("Etkin iş bitene kadar Playwright işlemi bekliyor.")
            version = self.active_version()
            base = self.base_version()
            if restore:
                if version == base and _selector(self.root) in (None, self._verified_backup()):
                    raise ValueError("Geri döndürülecek etkin Playwright güncellemesi yok.")
                target = self._verified_backup()
            else:
                if staged["version"] == version:
                    raise ValueError("Bu Playwright sürümü zaten etkin.")
                self._backup()
                if tree_digest(staged["site"]) != report["sha256"]:
                    raise ValueError("Playwright adayı karşılaştırmadan sonra değişti.")
                target = {"location": staged["site"].name, "version": staged["version"], "sha256": report["sha256"]}
                if staged["browsers"] is not None:
                    target.update(browsers=staged["browsers"].name, browsers_sha256=staged["browsers_sha256"])
            previous = _selector(self.root) or self._verified_backup()
            if not idle():
                raise BlockingIOError("Playwright etkinleştirilmeden önce yeni iş başladı.")
            write_file(self.journal, json.dumps({"old": previous, "new": target}) + "\n")
            try:
                write_file(self.marker, json.dumps(target) + "\n")
                test = self._check(target)
            except Exception:
                self.recover()
                raise ValueError("Playwright doğrulanamadı. Önceki sürüm geri yüklendi.")
            self.journal.unlink()
            return {"old": version, "new": target["version"], "test": test, "browsers": target.get("browsers")}

    def verify_startup(self, *, recover, idle):
        from .component_updates import write_file
        with DesktopInputLease():
            if not idle():
                raise BlockingIOError("Etkin iş bitene kadar Playwright doğrulaması bekliyor.")
            try:
                row = _selector(self.root)
                if row is None:
                    return False
                read_active(self.root)
                self._check(row)
                return False
            except (ValueError, OSError):
                if not recover:
                    raise
                backup = self._verified_backup()
                self._check(backup)
                write_file(self.marker, json.dumps(backup) + "\n")
                return True

    def recover(self):
        from .component_updates import write_file
        with DesktopInputLease():
            data = json.loads(self.journal.read_text())
            old = data["old"]
            location = str(old.get("location") or "")
            if not re.fullmatch(r"(release|backup)-\d+\.\d+\.\d+", location):
                raise ValueError("Playwright geri dönüş hedefi geçersiz.")
            if tree_digest(self.root / location) != old.get("sha256"):
                raise ValueError("Önceki Playwright dosyaları doğrulanamadı.")
            self._check(old)
            write_file(self.marker, json.dumps(old) + "\n")
            self.journal.unlink()


if __name__ == "__main__" and sys.argv[1:] == ["--probe"]:
    _probe_worker()
