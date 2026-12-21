"""Quota-free release discovery and transactional updates for project-owned binaries."""
from __future__ import annotations
from .paths import project_root as _yaver_root

from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timezone
import fcntl
import importlib.metadata as metadata
import json
import math
import os
from pathlib import Path
import platform
import re
import select
import shutil
import stat
from statistics import median
import subprocess
import sys
import tempfile
import time
from urllib.parse import urlparse
from urllib.request import Request, urlopen

from .computer_use import DIGESTS, INSTALL, DesktopInputLease, active_binary, binary_digest

GITHUB = "https://api.github.com/repos/"
ASSET = "computer-use-linux-x86_64-unknown-linux-gnu"
DEFAULTS = dict(discovery=True, comparison=True, automatic=False, rollback=True,
                notifications=True, prerelease=False, retention=3)
PERFORMANCE_METHOD = 3
PERFORMANCE_METRICS = {
    "ms": ("Süre", 0.25, 20),
    "cpu_ms": ("CPU", 0.25, 25),
    "pss_mib": ("PSS", 0.20, 18),
}
VERSION = re.compile(r"(?P<base>\d+\.\d+(?:\.\d+)?)(?P<pre>(?:a|b|rc|[-.]?(?:alpha|beta|preview|pre))\d*)?", re.I)


@dataclass(frozen=True)
class Component:
    id: str
    label: str
    purpose: str
    source: str = ""
    kind: str = ""
    package: str = ""
    dependencies: str = ""


CATALOG = (
    Component("computer-use", "Computer Use Linux", "KDE erişilebilirliği, pencere gözlemi ve girdi",
              "agent-sh/computer-use-linux", "github", dependencies="glibc, KWin, AT-SPI, XDG Desktop Portal, bubblewrap"),
    Component("playwright", "Playwright", "Yalıtılmış tarayıcı otomasyonu", "microsoft/playwright-python", "github",
              "playwright", "Sürümle eşleşen Chromium, FFmpeg ve Playwright sürücüsü"),
    Component("codex", "Codex CLI", "Abonelik sağlayıcısı ve App Server", "openai/codex", "github", "codex"),
    Component("agy", "Antigravity CLI / ACP", "Gemini aboneliği ve ACP taşıması",
              "https://antigravity.google/docs/changelog?tab=cli", "agy", "agy"),
    Component("mcp", "MCP", "Yaver’in yerleşik JSON-RPC istemcisi ve sunucusu",
              "https://modelcontextprotocol.io/specification/", dependencies="Python, Computer Use Linux, ACP"),
    Component("chromium", "Playwright Chromium", "Playwright ile eşleşen tarayıcı revizyonu",
              "https://playwright.dev/python/docs/release-notes", dependencies="Playwright"),
    Component("faster-whisper", "Faster Whisper", "Yerel konuşma tanıma motoru", "SYSTRAN/faster-whisper", "github",
              "faster-whisper", "CTranslate2, ONNX Runtime, PyAV, Whisper modelleri"),
    Component("whisper-models", "Whisper modelleri", "Yerel konuşma tanıma ağırlıkları",
              "https://huggingface.co/Systran", dependencies="Faster Whisper"),
    Component("silero", "Silero VAD", "Faster Whisper ile gelen konuşma algılama modeli",
              "https://github.com/snakers4/silero-vad/releases", dependencies="Faster Whisper ve ONNX Runtime"),
    Component("piper-tts", "Piper", "Yerel ses sentezi", "OHF-Voice/piper1-gpl", "github", "piper-tts", "ONNX Runtime"),
    Component("piper-models", "Piper sesleri", "Yerel Türkçe ses ağırlıkları",
              "https://huggingface.co/rhasspy/piper-voices", dependencies="Piper"),
    Component("pocket-tts", "Pocket TTS", "Ayrı ses ortamındaki yerel ses sentezi",
              "pocket-tts", "pypi", "pocket-tts", "Ayrı Python ortamı, pocket-tts-turkish ve Türkçe ses modeli"),
    Component("pocket-models", "Pocket TTS modelleri", "Ayrı ses ortamındaki model ağırlıkları",
              "https://huggingface.co/wite-tech/pocket-tts-turkish", dependencies="Pocket TTS"),
    Component("PySide6", "PySide6", "QML ve Qt Python bağları", "PySide6", "pypi", "PySide6",
              "Sürümleri eşleşen PySide6 Addons, Essentials ve shiboken6"),
    Component("qt", "Sistem Qt", "KDE ve sistem uygulamalarının Qt çalışma zamanı",
              "https://download.qt.io/official_releases/qt/", "qt", "qt6-base"),
    Component("ffmpeg", "FFmpeg", "Sistem ses ve video yardımcıları",
              "https://ffmpeg.org/releases/", "ffmpeg", "ffmpeg"),
    Component("python", "Python", "Yaver çalışma zamanı", "https://www.python.org/downloads/", "python", "python"),
    Component("portal", "XDG Desktop Portal", "Ekran ve fiziksel giriş izni",
              "flatpak/xdg-desktop-portal", "github", "xdg-desktop-portal", "KDE Portal, KWin"),
    Component("portal-kde", "KDE Portal", "Plasma ekran ve girdi Portal arka ucu",
              "https://download.kde.org/stable/plasma/", "kde", "xdg-desktop-portal-kde"),
    Component("at-spi", "AT-SPI", "Masaüstü erişilebilirlik veri yolu",
              "https://download.gnome.org/sources/at-spi2-core/", "gnome", "at-spi2-core"),
    Component("bubblewrap", "bubblewrap", "Computer Use işçisinin aygıt ve dosya sınırı",
              "containers/bubblewrap", "github", "bubblewrap"),
    Component("snapper", "Snapper", "Sistem anlık görüntü altyapısı",
              "openSUSE/snapper", "github", "snapper"),
)
PYTHON_DEPS_PURPOSES = {
    "ctranslate2": "Faster Whisper için hızlı yerel yapay zekâ çıkarım motoru",
    "onnxruntime": "Piper ses sentezi ve Silero konuşma algılama çalışma zamanı",
    "av": "Ses ve video akışlarını çözümleyen PyAV medya kütüphanesi",
    "numpy": "Ses işleme ve sayısal hesaplama altyapısı",
    "psutil": "Sistem Sağlığı ve Donanım Bilgileri kaynak ölçümü",
    "rapidocr": "Ekran görüntülerinden yerel metin okuma (OCR) motoru",
    "Pillow": "Ekran görüntüsü ve görsel boyutlandırma işleyici",
    "trafilatura": "Web sayfalarından temiz metin çıkaran araştırma aracı",
    "huggingface-hub": "Yerel konuşma ve ses modellerini indirme istemcisi",
    "packaging": "Bileşen sürüm ve bağımlılık uyumluluğu denetleyicisi",
    "PyYAML": "Yapılandırma ve model bildirim dosyası okuyucusu",
    "certifi": "Güvenli HTTPS bağlantıları için kök sertifika deposu",
}
PYTHON_DEPS = tuple(PYTHON_DEPS_PURPOSES.keys())
CATALOG += tuple(Component(p, p, PYTHON_DEPS_PURPOSES[p], p, "pypi", p) for p in PYTHON_DEPS)


# Rows the owner can act on or must know about. The rest follow a parent (models, the browser build), come with the
# distribution, or are libraries Yaver keeps current itself; those appear only while they need attention.
PRIMARY_COMPONENTS = frozenset({
    "yaver-app", "yaver-helpers", "yaver-muhafiz-erisim", "guardian-feeds", "computer-use", "playwright", "codex", "agy",
    "faster-whisper", "piper-tts", "pocket-tts", "PySide6",
})


def needs_attention(row):
    """A supporting component is shown while the owner can update it or its check failed."""
    if row.get("central_managed"):
        return bool(row.get("updatable"))
    if row.get("ownership_kind") == "system_pacman" or row.get("ownership_kind") == "bundled":
        return False  # updated with the system, or together with the component it belongs to
    return bool((row.get("compatibility") or {}).get("eligible"))


def visible_rows(rows):
    return [row for row in rows if (row.get("id") in PRIMARY_COMPONENTS and row.get("ownership_kind") != "not_installed")
            or needs_attention(row)]


def utc():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def upstream_url(component):
    if component.kind == "github":
        return f"https://github.com/{component.source}/releases"
    if component.kind == "pypi":
        return f"https://pypi.org/project/{component.source}/"
    return component.source


def version_key(text):
    match = VERSION.search(str(text).split(":")[-1])
    if not match:
        return None
    base = [int(n) for n in match["base"].split(".")]
    base.extend([0] * (3 - len(base)))
    pre = (match["pre"] or "").lower().lstrip(".-")
    phase = 3 if not pre else 2 if pre.startswith("rc") else 1 if pre.startswith("b") else 0
    serial = re.search(r"\d+", pre)
    return (*base, phase, int(serial[0]) if serial else 0)


def fetch(url, *, limit=12 * 1024 * 1024):
    request = Request(url, headers={"User-Agent": "Yaver-Linux/component-updates",
                                    "Accept": "application/json, text/html;q=0.8"})
    with urlopen(request, timeout=7) as response:
        host = urlparse(response.geturl()).hostname
        if host not in {"api.github.com", "github.com", "release-assets.githubusercontent.com",
                        "objects.githubusercontent.com", "pypi.org", "antigravity.google",
                        "www.python.org", "ffmpeg.org", "download.qt.io", "download.kde.org",
                        "download.gnome.org", "raw.githubusercontent.com"}:
            raise ValueError("Yayımlayan kaynak adresi doğrulanamadı.")
        data = response.read(limit + 1)
    if len(data) > limit:
        raise ValueError("Kaynak yanıtı boyut sınırını aştı.")
    return data


def highlights(body):
    patterns = (
        ("Güvenlik düzeltmesi bildiriliyor.", r"securit|\brustsec-|\bcve-|\bghsa-"),
        ("Kritik hata düzeltmesi bildiriliyor.", r"\bcritical\b|data loss|crash|deadlock"),
        ("Hata düzeltmeleri bildiriliyor.", r"\bfix(?:ed|es)?\b|bugfix"),
        ("Geriye uyumsuz değişiklik bildiriliyor.", r"breaking|incompatible"),
        ("Kullanımdan kaldırılan özellik bildiriliyor.", r"deprecat|removed"),
        ("Uyumluluk veya asgari sürüm değişikliği bildiriliyor.", r"requir|minimum|compatib"),
        ("Performans iyileştirmesi bildiriliyor.", r"performan|latency|faster|memory usage"),
        ("Portal veya klavye davranışı değişiyor.", r"remotedesktop|wayland keysyms|portal keysyms"),
        ("Çok satırlı metin ve satır sonu davranışı ele alınıyor.", r"\bnewline\b|line breaks|\bcrlf\b"),
    )
    return [label for label, pattern in patterns if re.search(pattern, body, re.I)]


def release(component, prerelease, requester=fetch):
    kind, source = component.kind, component.source
    if kind == "github":
        endpoint = GITHUB + source + ("/releases?per_page=8" if prerelease else "/releases/latest")
        payload = json.loads(requester(endpoint))
        if isinstance(payload, list):
            payload = next((x for x in payload if not x.get("draft") and version_key(x.get("tag_name"))), {})
        tag = str(payload.get("tag_name", ""))
        if not version_key(tag) or payload.get("draft") or (payload.get("prerelease") and not prerelease):
            raise ValueError("Uygun resmî sürüm bulunamadı.")
        url = str(payload.get("html_url") or "")
        if not url.startswith(f"https://github.com/{source}/releases/"):
            url = upstream_url(component)
        # Normalize prefixed release tags such as openai/codex's `rust-v0.174.0` -> `0.174.0`
        display_tag = tag
        if component.id == "codex":
            m_ver = VERSION.search(tag)
            if m_ver:
                display_tag = m_ver.group(0)
        info = dict(available=display_tag, raw_tag=tag, date=str(payload.get("published_at") or "")[:10], url=url,
                    highlights=highlights(str(payload.get("body") or "")), prerelease=bool(payload.get("prerelease")))
        if component.id == "computer-use":
            for asset in payload.get("assets", []):
                if asset.get("name") == ASSET and asset.get("browser_download_url") == (
                        f"https://github.com/{source}/releases/download/{tag}/{ASSET}"):
                    info.update(asset=asset["browser_download_url"], digest=str(asset.get("digest") or "").removeprefix("sha256:"))
                    break
        return info
    if kind == "pypi":
        payload = json.loads(requester(f"https://pypi.org/pypi/{source}/json"))
        candidates = payload.get("releases") or {}
        tags = [tag for tag, files in candidates.items() if version_key(tag) and
                (prerelease or version_key(tag)[3] == 3) and any(not file.get("yanked") for file in files)]
        tag = max(tags, key=version_key)
        dates = sorted(str(f.get("upload_time_iso_8601") or "") for f in candidates[tag] if not f.get("yanked"))
        return dict(available=tag, date=dates[0][:10] if dates else "",
                    url=f"https://pypi.org/project/{source}/{tag}/", highlights=[])
    if kind == "gnome":
        payload = json.loads(requester(source + "cache.json"))
        releases = payload[1][component.package]
        tag = max((tag for tag in releases if version_key(tag) and
                   (prerelease or version_key(tag)[1] % 2 == 0)), key=version_key)
        notes = releases[tag].get("news")
        return dict(available=tag, date="", url=source + notes if notes else source, highlights=[])
    html = requester(source).decode("utf-8", "replace")
    if kind == "python":
        versions = re.findall(r'<span class="release-number">\s*<a href="(/downloads/release/python-[\w-]+/)">Python (\d+\.\d+\.\d+(?:(?:a|b|rc)\d+)?)</a>', html)
        versions = [(url, tag) for url, tag in versions if prerelease or version_key(tag)[3] == 3]
        if not versions:
            raise ValueError("Python yayımlama listesinden uygun sürüm okunamadı.")
        suffix, tag = max(versions, key=lambda item: version_key(item[1]))
        return dict(available=tag, date="", url="https://www.python.org" + suffix, highlights=[])
    expressions = {"agy": r"Antigravity CLI (\d+\.\d+\.\d+)", "ffmpeg": r"ffmpeg-(\d+\.\d+(?:\.\d+)?)\.tar\.xz",
                   "archive": r'href="(\d+\.\d+\.\d+)/"', "kde": r'href="(\d+\.\d+\.\d+)/"',
                   "qt": r'href="(\d+\.\d+)/"'}
    tags = re.findall(expressions[kind], html)
    if not tags:
        raise ValueError("Resmî sayfadan sürüm bilgisi okunamadı.")
    tag = max(tags, key=version_key)
    if kind == "qt":
        return release(Component(component.id, component.label, component.purpose,
                                 source + tag + "/", "archive"), prerelease, requester)
    if kind == "kde":
        source = "https://kde.org/announcements/plasma/" + tag + "/"
    return dict(available=tag, date="", url=source, highlights=[])


def command(*args):
    try:
        result = subprocess.run(args, check=True, capture_output=True, text=True, timeout=3)
        return result.stdout.strip()
    except (subprocess.SubprocessError, OSError):
        return ""


def package_owner(path):
    if not path:
        return "Kurulu değil"
    resolved = str(Path(path).resolve())
    pacman = shutil.which("pacman")
    if pacman and (name := command(pacman, "-Qoq", "--", resolved)):
        return "AUR / yerel pacman" if command(pacman, "-Qm", "--", name) else "pacman"
    if resolved.startswith(("/var/lib/flatpak/", str(Path.home() / ".local/share/flatpak") + "/")):
        return "Flatpak"
    return "Haricî kurulum"


def dist_version(name, distributions=None, *, python_exe=None):
    import importlib
    importlib.invalidate_caches()
    if python_exe is not None and Path(python_exe).parent.parent != Path(sys.executable).parent.parent:
        sites = [str(p) for p in Path(python_exe).parent.parent.glob("lib/python*/site-packages")]
        if sites:
            dists = metadata.distributions(name=name, path=sites)
            return next((str(d.version) for d in dists), "")
    try:
        return (distributions or metadata).version(name)
    except metadata.PackageNotFoundError:
        return ""


def _resolve_pocket_python(values=None) -> Path | None:
    override = os.environ.get("YAVER_POCKET_PYTHON", "").strip()
    if override:
        p = Path(override)
        if p.is_file():
            return p
    from .audio.pocket import assets
    try:
        py_str, _ = assets(values or {})
    except (ValueError, OSError):
        py_str = ""
    if py_str and Path(py_str).is_file():
        return Path(py_str)
    return None


def _non_updatable_reason_tr(ownership_kind: str, owner: str, installed: str, component_id: str = "") -> str:
    if ownership_kind == "system_pacman":
        return (
            "CachyOS/Arch sistem paketi (pacman). Tek paket (kısmi) güncelleme bağımlılıkları bozabileceği için burada "
            "güncellenmez; Yazılım Bilgileri → Sistem güncellemesi ile onaylı tam sistem güncellemesinin (pacman -Syu) parçası olarak güncellenir."
        )
    if ownership_kind == "external_cli":
        return (
            f"Haricî CLI aracı ({owner}). Yaver bu aracı doğrudan değiştirmez; "
            "sistem paket yöneticisi (pacman/AUR) veya aracın kendi güncelleyicisi ile güncelleyebilirsiniz."
        )
    if ownership_kind == "separate_venv":
        return (
            "Ayrı ses Python sanal ortamı bulunamadı veya yazılabilir değil. "
            "Ayarlar → Ses bölümünden Pocket TTS sanal ortam yolunu doğrulayın."
        )
    if ownership_kind == "bundled":
        if component_id == "chromium":
            return "Playwright sürümüyle eşleşen tarayıcı; Playwright güncellendiğinde birlikte güncellenir."
        if component_id == "mcp":
            return "Yaver çekirdeğine yerleşiktir; Yaver uygulaması güncellendiğinde birlikte güncellenir."
        if component_id == "silero":
            return "Faster Whisper paketiyle birlikte gelir; Faster Whisper güncellendiğinde güncellenir."
        if component_id in {"whisper-models", "piper-models", "pocket-models"}:
            return "Yerel ses/konuşma model ağırlıkları; üst ses motoru ve Ses ayarları üzerinden yönetilir."
        return "Bağlı bileşen; üst bileşenle birlikte yönetilir."
    if ownership_kind == "not_installed" or not installed:
        return "Bu isteğe bağlı bileşen etkin ortamda kurulu değil; gerekmedikçe kurulması şart değildir."
    return "Bu bileşen Yaver güncelleyicisi dışında yönetilir."


def inventory(root=INSTALL, values=None, *, playwright_root=None, python_exe=None):
    values = values or {}
    project = _yaver_root()
    target_py = Path(python_exe or sys.executable)
    pacman = shutil.which("pacman")
    owned_names = {item.package for item in CATALOG if item.package and
                   (item.id in {"qt", "ffmpeg", "python", "portal", "portal-kde", "at-spi", "bubblewrap", "snapper"})}
    system = {}
    if pacman:
        # One query keeps inventory inexpensive and works with any subset installed.
        system = {name: version for line in command(pacman, "-Q").splitlines()
                  if len(parts := line.split(maxsplit=1)) == 2
                  for name, version in [parts] if name in owned_names}
    from .venv_updater import ALL_UPDATABLE_VENV_PACKAGES, is_isolated_venv
    venv_ok = is_isolated_venv(target_py)
    rows = []
    for component in CATALOG:
        key = component.id
        installed, owner, ownership_kind = "", "Bağlı bileşen", "bundled"
        if key == "computer-use":
            ownership_kind = "jarvis_binary"
            try:
                tag, path, _ = active_binary(root)
                installed = tag if path.is_file() else ""
                owner = "Yaver tarafından yönetilen"
            except (ValueError, OSError):
                owner = "Kurulum okunamadı"
        elif key in {"agy", "codex"}:
            ownership_kind = "external_cli"
            path = shutil.which(component.package)
            installed = (VERSION.search(raw)[0] if path and (raw := command(path, "--version"))
                         and VERSION.search(raw) else "")
            owner = package_owner(path)
        elif key in owned_names or component.package in owned_names:
            ownership_kind = "system_pacman"
            installed = system.get(component.package, "")
            owner = "pacman" if installed else "Kurulu değil veya sürüm okunamadı"
            if key == "python":
                installed = installed or platform.python_version()
                owner = package_owner(sys.executable)
        elif key == "pocket-tts":
            ownership_kind = "separate_venv"
            pocket_py = _resolve_pocket_python(values)
            has_turkish_pkg = False
            if pocket_py:
                sites = list(pocket_py.parent.parent.glob("lib/python*/site-packages"))
                site_strs = [str(p) for p in sites]
                distributions = metadata.distributions(name="pocket-tts", path=site_strs)
                installed = next((str(dist.version) for dist in distributions), "")
                tr_dists = metadata.distributions(name="pocket-tts-turkish", path=site_strs)
                has_turkish_pkg = any(True for _ in tr_dists)
            if installed and not has_turkish_pkg:
                owner = "Ayrı ses ortamı (.venv · pocket-tts-turkish eksik)"
            else:
                owner = "Ayrı ses ortamı (.venv)" if installed else "Kurulu değil veya sürüm okunamadı"
        elif key == "playwright":
            ownership_kind = "jarvis_overlay"
            from .playwright_updates import ROOT, baseline_site, read_active
            try:
                overlay, installed = read_active(playwright_root or ROOT)
                baseline_site()
                owner = "Yaver sürüm alanı" if overlay else "Proje Python ortamı"
            except metadata.PackageNotFoundError:
                owner = "Kurulu değil"
            except (OSError, ValueError):
                if not installed:
                    owner = "Etkin kurulum doğrulanamadı"
        elif component.package:
            installed = dist_version(component.package, python_exe=target_py)
            if installed:
                in_proj_venv = (target_py.parent.parent == project / ".venv") or venv_ok
                owner = "Proje Python ortamı (.venv)" if in_proj_venv else "Sistem / haricî Python ortamı"
                ownership_kind = "jarvis_venv" if (key in ALL_UPDATABLE_VENV_PACKAGES and venv_ok) else "external_python"
            else:
                owner = "Kurulu değil"
                ownership_kind = "not_installed"
        elif key == "chromium":
            try:
                from .playwright_updates import ROOT, active_browsers, browser_manifest, read_active
                pw_root = playwright_root or ROOT
                overlay, _ = read_active(pw_root)
                spec = next(x for x in browser_manifest(overlay) if x["name"] == "chromium")
                base = (active_browsers(pw_root)
                        or Path(os.environ.get("PLAYWRIGHT_BROWSERS_PATH") or project / ".playwright-browsers"))
                if (base / ("chromium-" + spec["revision"]) / "chrome-linux64/chrome").is_file():
                    installed = f'{spec["browserVersion"]} ({spec["revision"]})'
            except (OSError, ValueError, StopIteration, metadata.PackageNotFoundError):
                pass
        elif key == "mcp":
            installed = "Yaver yerleşik"
        elif key == "silero":
            try:
                model = metadata.distribution("faster-whisper").locate_file("faster_whisper/assets/silero_vad_v6.onnx")
                installed = f"v6 (Faster Whisper {dist_version('faster-whisper')})" if model.is_file() else ""
            except metadata.PackageNotFoundError:
                pass
        elif key == "whisper-models":
            installed = ", ".join(p.name.removeprefix("faster-whisper-")
                                  for p in sorted((project / ".models").glob("faster-whisper-*")) if (p / "model.bin").is_file())
        elif key == "piper-models":
            installed = ", ".join(p.stem for p in sorted((project / ".models").glob("*.onnx")))
        elif key == "pocket-models":
            from .audio.pocket import assets
            try:
                _, model = assets(values)
            except (ValueError, OSError):
                model = ""
            installed = Path(model).name if model else ""
        pocket_py_for_row = _resolve_pocket_python(values) if key == "pocket-tts" else None
        is_pocket_managed = bool(key == "pocket-tts" and pocket_py_for_row and is_isolated_venv(pocket_py_for_row) and installed)
        is_venv_managed = bool((key in ALL_UPDATABLE_VENV_PACKAGES and key not in {"playwright", "pocket-tts"} and venv_ok and installed) or is_pocket_managed)
        rows.append(dict(
            id=key, label=component.label, purpose=component.purpose, installed=installed,
            owner=owner, ownership_kind=ownership_kind, dependencies=component.dependencies,
            managed=bool(key in {"computer-use", "playwright"} or is_venv_managed),
            venv_managed=is_venv_managed,
            update_reason_tr="" if (key in {"computer-use", "playwright"} or is_venv_managed)
            else _non_updatable_reason_tr(ownership_kind, owner, installed, key),
            url=upstream_url(component), status="Kurulu değil" if ownership_kind == "not_installed" else "Henüz kontrol edilmedi",
        ))
    return rows


def write_file(path, text):
    path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", encoding="utf-8", delete=False) as handle:
        temporary = Path(handle.name)
        try:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
            os.replace(temporary, path)
            fd = os.open(path.parent, os.O_DIRECTORY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        finally:
            temporary.unlink(missing_ok=True)


def load_json(path, default):
    try:
        return json.loads(path.read_text())
    except (OSError, ValueError):
        return default


@contextmanager
def component_state_lock(profile):
    """Share the profile's update state between the GUI and the oneshot timer."""
    path = Path(profile) / "component-updates.lock"
    path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    descriptor = os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW | os.O_CLOEXEC, 0o600)
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid() or info.st_mode & 0o077:
            raise PermissionError("Bileşen durumu kilidi güvenilir değil.")
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield
    finally:
        os.close(descriptor)


def important_updates(rows, previous):
    return [row["label"] for row in rows if row["status"] == "Yeni sürüm var" and
            previous.get(row["id"]) != row.get("available") and
            any(note.startswith(("Güvenlik", "Kritik", "Hata", "Geriye uyumsuz"))
                for note in row.get("highlights", []))]


def check_daily_components(profile, *, root=INSTALL, service_factory=None):
    """Timer entry point. It performs discovery only, without requiring a GUI."""
    from .preferences import Preferences
    try:
        with component_state_lock(profile):
            service = (service_factory or ComponentUpdates)(profile, root=root)
            today = datetime.now().date().isoformat()
            if not service.policies["discovery"] or service.state.get("day") == today:
                return {"status": "not-due", "day": today}
            values = Preferences(profile).values
            previous = {row["id"]: row.get("available") for row in service.state["rows"]}
            rows = service.check(values)
            important = important_updates(rows, previous)
            if important and service.policies["notifications"] and values.get("desktopNotifications", True):
                from .agent.automation import send_kde_notification
                send_kde_notification("Önemli bileşen güncellemesi", ", ".join(important))
            return {"status": "checked", "day": today, "components": len(rows),
                    "unavailable": sum(bool(row.get("stale")) for row in rows)}
    except BlockingIOError:
        return {"status": "busy"}


def paired_benchmark(before, after, *, idle=lambda: True):
    """Alternate order to limit warm-cache bias and apply noise floors to paired results."""
    samples = ([], [])
    for order in ((0, 1), (1, 0), (0, 1)):
        for index in order:
            if not idle():
                raise BlockingIOError("Etkin iş bitene kadar karşılaştırma bekliyor.")
            samples[index].append((before, after)[index]())
    results = [dict(rows[0]) for rows in samples]
    regressions = []
    missing = []
    for key, (label, ratio, floor) in PERFORMANCE_METRICS.items():
        old, new = [[row.get(key) for row in rows] for rows in samples]
        if not all(type(v) in (int, float) and math.isfinite(v) and v >= 0 for v in old + new):
            missing.append(label)
            for result in results:
                result.pop(key, None)
            continue
        med_old, med_new = median(old), median(new)
        results[0][key], results[1][key] = med_old, med_new
        noise = max(median(abs(v - med_old) for v in old), median(abs(v - med_new) for v in new))
        delta = median(b - a for a, b in zip(old, new))
        if delta > max(floor, med_old * ratio, 3 * noise):
            regressions.append(f"{label} {med_old:g} → {med_new:g}")
    return dict(before=results[0], after=results[1], method=PERFORMANCE_METHOD,
                samples=len(samples[0]), regressions=regressions, missing_metrics=missing)


def performance_policy(report, highlights=(), *, accept_tradeoff=False):
    regressions = report.get("regressions", [])
    if regressions:
        justified = any(note.startswith(("Güvenlik", "Kritik")) for note in highlights)
        if not (justified and accept_tradeoff):
            details = ", ".join(regressions)
            decision = ("Güvenlik veya kritik düzeltme için ayrı açık onay gerekli."
                        if justified else "Aday etkinleştirilmedi.")
            raise ValueError(f"Ölçülen performans gerilemesi. {details}. {decision}")


def probe_binary(path, idle=lambda: True):
    """Deterministic bounded MCP compatibility and security smoke test, without input."""
    if not idle():
        raise BlockingIOError("Etkin iş bitene kadar sürüm testi bekliyor.")
    required = {"get_app_state", "list_windows", "get_tree_page", "run_batch", "press_key", "screenshot",
                "type_text", "click", "set_value"}
    start = time.monotonic()
    env = {k: os.environ[k] for k in ("HOME", "LANG", "XDG_RUNTIME_DIR", "WAYLAND_DISPLAY",
           "DBUS_SESSION_BUS_ADDRESS", "XDG_SESSION_TYPE", "XDG_CURRENT_DESKTOP") if k in os.environ}
    env.update(PATH="/usr/bin", COMPUTER_USE_LINUX_FORCE_PORTAL_KEYBOARD="1",
               COMPUTER_USE_LINUX_FORCE_PORTAL_POINTER="1", COMPUTER_USE_LINUX_PERSIST_REMOTE_DESKTOP="0")
    with subprocess.Popen([path, "mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          env=env, bufsize=0) as proc:
        try:
            def request(method, identity, params=None):
                msg = {"jsonrpc": "2.0", "method": method}
                if params is not None:
                    msg["params"] = params
                if identity is not None:
                    msg["id"] = identity
                proc.stdin.write(json.dumps(msg).encode() + b"\n")
                if identity is None:
                    return {}
                if not select.select([proc.stdout], [], [], 4)[0]:
                    raise TimeoutError("MCP yanıtı zamanında alınamadı.")
                raw = bytearray()
                while b"\n" not in raw and len(raw) < 1024 * 1024:
                    if not select.select([proc.stdout], [], [], 4)[0]:
                        raise TimeoutError("MCP yanıtı eksik.")
                    chunk = os.read(proc.stdout.fileno(), 65536)
                    if not chunk:
                        break
                    raw.extend(chunk)
                return json.loads(raw)["result"]

            handshake = request("initialize", 1, {"protocolVersion": "2025-03-26", "capabilities": {},
                        "clientInfo": {"name": "jarvis-component-check", "version": "1"}})
            request("notifications/initialized", None)
            tools = {item["name"] for item in request("tools/list", 2).get("tools", [])}
            if not required <= tools or tools & {"run_shell", "js", "js_reset"}:
                raise ValueError("MCP araç sözleşmesi veya kabuk sınırı doğrulanamadı.")
            import psutil
            tree = psutil.Process(proc.pid)
            pss = sum(getattr(p.memory_full_info(), "pss", 0) for p in [tree, *tree.children(recursive=True)])
            cpu = tree.cpu_times()
            return dict(protocol=handshake.get("protocolVersion"), tools=len(tools),
                        ms=round(1000 * (time.monotonic() - start), 2),
                        cpu_ms=round(1000 * (cpu.user + cpu.system + cpu.children_user + cpu.children_system), 2),
                        pss_mib=round(pss / (1024 * 1024), 2))
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                proc.kill()


class ComponentUpdates:
    """Catalog discovery and the versioned Computer Use binary transaction."""

    def __init__(self, profile, *, root=INSTALL, reader=fetch, tester=probe_binary, idle=lambda: True,
                 playwright_root=None, python_exe=None, app_update_manager=None):
        self.profile = Path(profile)
        self.root = Path(root)
        self.playwright_root = playwright_root
        self.python_exe = Path(python_exe or sys.executable)
        self.reader = reader
        self.tester = tester
        self.idle = idle
        self.app_update_manager = app_update_manager
        self.state_path = self.profile / "component-updates.json"
        self.journal = self.root / "transaction.json"
        self.backups = self.root / "backups"
        from .venv_updater import VenvComponentUpdater
        self.venv_updater = VenvComponentUpdater(self.root / "wheel-backups", python_exe=self.python_exe, reader=reader)
        self._last_values: dict = {}
        self.reload()

    def _python_for_component(self, component_id: str, values=None) -> Path:
        if component_id == "pocket-tts":
            pocket_py = _resolve_pocket_python(values if values is not None else self._last_values)
            if pocket_py is not None:
                return pocket_py
        return self.python_exe

    def _updater_for_component(self, component_id: str, values=None):
        if component_id == "pocket-tts":
            from .venv_updater import VenvComponentUpdater
            pocket_py = _resolve_pocket_python(values if values is not None else self._last_values)
            if pocket_py is None:
                raise ValueError("Pocket TTS ayrı Python sanal ortamı bulunamadı.")
            return VenvComponentUpdater(self.root / "wheel-backups", python_exe=pocket_py, reader=self.reader)
        return self.venv_updater

    def reload(self):
        self.state = load_json(self.state_path, {})
        if not isinstance(self.state, dict):
            self.state = {}
        self.state.setdefault("rows", [])
        self.state.setdefault("history", [])
        self.state.setdefault("policies", {})
        self.policies = {**DEFAULTS, **self.state["policies"]}

    def save(self):
        write_file(self.state_path, json.dumps(self.state, ensure_ascii=False, indent=2) + "\n")

    def set_policy(self, name, value):
        if name not in DEFAULTS:
            raise ValueError("Bilinmeyen güncelleme ilkesi.")
        self.policies[name] = value
        self.state["policies"] = dict(self.policies)
        self.save()

    def _repo_has_newer(self, row):
        """True when the local pacman sync database offers a newer build than the installed one (no root,
        no network; the database is as fresh as the last full system update)."""
        pkg = str(row.get("package") or next((c.package for c in CATALOG if c.id == row.get("id")), "") or "")
        pacman = shutil.which("pacman")
        if not pkg or not pacman or not re.fullmatch(r"[A-Za-z0-9@._+-]{1,80}", pkg):
            return True  # cannot tell: keep the conservative "update available" signal
        raw = command(pacman, "-Si", pkg) or ""
        m = re.search(r"^(?:Version|Sürüm)\s*:\s*(\S+)", raw, re.MULTILINE)
        if not m:
            return True
        vercmp = shutil.which("vercmp")
        if vercmp:
            try:
                out = subprocess.run([vercmp, m.group(1), str(row.get("installed") or "")], capture_output=True,
                                     text=True, timeout=3, check=False).stdout.strip()
                return int(out or "0") > 0
            except (OSError, ValueError, subprocess.SubprocessError):
                return True
        return m.group(1) != str(row.get("installed") or "")

    def _evaluate_row_status(self, row, avail_raw, *, highlights=None, prerelease=False):
        """Recompute status, source lag, compatibility, and backup flag from LIVE installed vs available."""
        from .venv_updater import assess_venv_compatibility
        avail = str(avail_raw or "")
        if row["id"] == "codex" and avail:
            m_ver = VERSION.search(avail)
            if m_ver:
                avail = m_ver.group(0)
        installed_v = version_key(row.get("installed", ""))
        available_v = version_key(avail)
        source_lag = False
        source_reported = ""
        if row.get("ownership_kind") == "not_installed":
            status = "Kurulu değil (isteğe bağlı)"
        elif installed_v is None:
            status = "Kurulu sürüm doğrulanamadı"
        elif available_v is None:
            status = row.get("status") or "Henüz kontrol edilmedi"
        elif available_v > installed_v and row.get("ownership_kind") == "system_pacman" and not self._repo_has_newer(row):
            # Upstream is ahead, but Arch/CachyOS repositories do not ship it yet: nothing to install now,
            # and a partial/foreign install would break the rolling system.
            status = "Üst kaynakta yeni sürüm var; dağıtım deposuna henüz gelmedi"
        elif available_v > installed_v and row["id"] == "computer-use" and avail not in DIGESTS:
            # Yaver installs only reviewed builds; offering this one would end in a digest error.
            status = f"{avail} incelemede; kurulu sürüm kullanılıyor"
        elif available_v > installed_v:
            status = "Yeni sürüm var"
        elif available_v < installed_v:
            source_lag = True
            source_reported = avail
            if row["id"] == "agy":
                status = f"Kurulu sürüm güncel (değişiklik günlüğü {source_reported} sürümünde)"
                avail = row["installed"]
            else:
                status = "Kaynak kurulu sürümden eski bir kayıt gösteriyor"
        else:
            status = "Kaynak ve kurulu sürüm eşleşiyor"
        target_py = self._python_for_component(row["id"])
        compat = assess_venv_compatibility(
            row["id"],
            row.get("installed", ""),
            avail,
            highlights=highlights,
            prerelease=bool(prerelease),
            python_exe=target_py,
        )
        if status == "Yeni sürüm var" and compat.get("tier") == "blocked_compat":
            status = "Uyumsuz sürüm"
        has_venv_bk = bool(self.venv_updater.list_backups(row["id"])) if row.get("venv_managed") else False
        reason_tr = row.get("update_reason_tr") or ""
        if not reason_tr and row.get("venv_managed"):
            reason_tr = str(compat.get("reason_tr") or "")
        return {
            "available": avail,
            "status": status,
            "source_lag": source_lag,
            "source_reported": source_reported,
            "compatibility": compat,
            "has_backup": has_venv_bk,
            "update_reason_tr": reason_tr,
        }

    def _central_platform_rows(self, *, allow_network: bool = False) -> list[dict]:
        """Collect unified status rows for Yaver main app, signed helpers, access monitor, and security feeds."""
        from .central_update_providers import (
            inspect_guardian_feeds_component,
            inspect_muhafiz_erisim_component,
            inspect_yaver_app_component,
            inspect_yaver_helpers_component,
        )
        stamp = utc()
        rows = [
            inspect_yaver_app_component(self.app_update_manager, allow_network=allow_network),
            inspect_yaver_helpers_component(check_gpg=True),
            inspect_muhafiz_erisim_component(),
            inspect_guardian_feeds_component(self.profile, allow_network=allow_network),
        ]
        for r in rows:
            if not r.get("checked"):
                r["checked"] = stamp
        return rows

    def refresh_installed_state(self, values=None, *, save=True):
        """Fast, local, zero-network sync of REAL installed versions, ownership, compatibility & backups.
        Heals stale cached component-updates.json without waiting for a daily check."""
        if values is not None:
            self._last_values = dict(values)
        previous = {row["id"]: row for row in self.state.get("rows", []) if isinstance(row, dict) and row.get("id")}
        fresh_rows = inventory(self.root, values, playwright_root=self.playwright_root, python_exe=self.python_exe)
        jobs = {c.id: c for c in CATALOG if c.kind}
        merged = []
        for row in fresh_rows:
            cid = row["id"]
            old = previous.get(cid) or {}
            if cid not in jobs:
                # Preserve verified chromium status if installed matches
                keep_avail = old.get("available") if cid == "chromium" else None
                merged.append({
                    **row,
                    **({"available": keep_avail, "checked": old.get("checked", ""), "date": old.get("date", "")} if keep_avail else {}),
                    "status": old.get("status") if (cid == "chromium" and old.get("available") == row.get("installed")) else "Sürüm bağlı bileşenle yönetilir veya yalnızca kaynak bağlantısı mevcut",
                })
                continue
            avail = old.get("available")
            if avail:
                eval_fields = self._evaluate_row_status(
                    row, avail,
                    highlights=old.get("highlights"),
                    prerelease=bool(old.get("prerelease")),
                )
                extra = {
                    k: old[k]
                    for k in ("date", "url", "highlights", "prerelease", "checked", "digest", "asset", "stale")
                    if k in old
                }
                if old.get("installed") == row.get("installed"):
                    if old.get("comparison"):
                        extra["comparison"] = old["comparison"]
                    if old.get("browserComparison"):
                        extra["browserComparison"] = old["browserComparison"]
                merged.append({**row, **extra, **eval_fields})
            else:
                from .venv_updater import assess_venv_compatibility
                compat = assess_venv_compatibility(cid, row.get("installed", ""), "", python_exe=self.python_exe)
                has_venv_bk = bool(self.venv_updater.list_backups(cid)) if row.get("venv_managed") else False
                merged.append({**row, "compatibility": compat, "has_backup": has_venv_bk})
        central = self._central_platform_rows(allow_network=False)
        self.state["rows"] = central + merged
        if save:
            self.save()
        return self.state["rows"]

    def venv_backup_summary(self):
        """Return list of local verified `.venv` wheel backups for UI display."""
        labels = {c.id: c.label for c in CATALOG}
        items = []
        for b in self.venv_updater.list_backups():
            bdir = Path(str(b.get("backup_dir") or ""))
            size = sum(w.stat().st_size for w in bdir.glob("*.whl") if w.is_file()) if bdir.is_dir() else 0
            cid = str(b.get("component") or "")
            pkgs_before = b.get("packages_before") or {}
            pkgs_target = b.get("packages_target") or {}
            old_v = pkgs_before.get(cid) or next(iter(pkgs_before.values()), "")
            new_v = pkgs_target.get(cid) or next(iter(pkgs_target.values()), "")
            items.append({
                "component": cid,
                "label": labels.get(cid, cid),
                "backup_id": str(b.get("backup_id") or ""),
                "created": str(b.get("created_at") or ""),
                "old": str(old_v),
                "new": str(new_v),
                "size": int(size),
            })
        return items

    def check(self, values=None):
        if values is not None:
            self._last_values = dict(values)
        previous = {row["id"]: row for row in self.state["rows"]}
        rows = inventory(self.root, values, playwright_root=self.playwright_root, python_exe=self.python_exe)
        jobs = {c.id: c for c in CATALOG if c.kind}
        stamp = utc()
        def discover(row):
            if row["id"] not in jobs:
                return {**row, "status": "Sürüm bağlı bileşenle yönetilir veya yalnızca kaynak bağlantısı mevcut"}
            try:
                data = release(jobs[row["id"]], bool(self.policies["prerelease"]), self.reader)
                eval_fields = self._evaluate_row_status(
                    row,
                    data.get("available", ""),
                    highlights=data.get("highlights"),
                    prerelease=bool(data.get("prerelease")),
                )
                data["available"] = eval_fields["available"]
                old = previous.get(row["id"], {})
                if (old.get("available"), old.get("digest"), old.get("installed")) == (
                        data["available"], data.get("digest"), row["installed"]):
                    data["comparison"] = old.get("comparison")
                    if old.get("browserComparison"):
                        data["browserComparison"] = old["browserComparison"]
                return {
                    **row,
                    **data,
                    **eval_fields,
                    "checked": stamp,
                }
            except (OSError, ValueError, KeyError, TypeError) as exc:
                old = previous.get(row["id"], {})
                cached = {key: old[key] for key in ("available", "date", "url", "highlights")
                          if old.get(key)}
                status = ("Kaynak kota sınırına ulaştı" if getattr(exc, "code", None) in (403, 429)
                          else "Kaynak doğrulanamadı veya çevrimdışı")
                return {**row, **cached, "status": status, "checked": stamp, "stale": True}
        with ThreadPoolExecutor(max_workers=6, thread_name_prefix="jarvis-release") as pool:
            discovered = list(pool.map(discover, rows))
        central = self._central_platform_rows(allow_network=True)
        self.state["rows"] = central + discovered
        self._chromium_release(stamp)
        self.state["day"] = datetime.now().date().isoformat()
        self.state["last_check"] = stamp
        self.save()
        return self.state["rows"]

    def _chromium_release(self, stamp):
        rows = {row["id"]: row for row in self.state["rows"]}
        if "chromium" not in rows or "playwright" not in rows:
            return
        chromium, playwright = rows["chromium"], rows["playwright"]
        tag = playwright.get("available", "")
        if playwright.get("stale") or not re.fullmatch(r"v\d+\.\d+\.\d+", tag):
            return
        if self.note_verified_browser_revision(stamp):
            return
        url = f"https://raw.githubusercontent.com/microsoft/playwright/{tag}/packages/playwright-core/browsers.json"
        try:
            manifest = json.loads(self.reader(url))
            spec = next(b for b in manifest["browsers"] if b["name"] == "chromium")
            available = str(spec["browserVersion"]) + " (" + str(spec["revision"]) + ")"
            chromium.update(available=available, date=playwright.get("date", ""), checked=stamp,
                            status="Playwright sürümüyle birlikte yönetilir")
        except (OSError, ValueError, KeyError, StopIteration):
            chromium.update(stale=True, checked=stamp, status="Aday Playwright tarayıcı bildirimi doğrulanamadı")

    def note_verified_browser_revision(self, stamp):
        rows = {row["id"]: row for row in self.state["rows"]}
        chromium = rows.get("chromium", {})
        playwright = rows.get("playwright", {})
        report = playwright.get("browserComparison") or {}
        candidate = str(playwright.get("available", "")).removeprefix("v")
        installed = chromium.get("installed", "")
        browser = report.get("after", {}).get("browser")
        if (not chromium or not candidate or playwright.get("stale") or report.get("new") != candidate or not browser
                or report.get("before", {}).get("browser") != browser
                or not installed.startswith(browser + " (")):
            return False
        chromium.update(available=installed, date=playwright.get("date", ""), checked=stamp, stale=False,
                        status="Aday paketin ve Chromium revizyonunun bütünlüğü yerelde doğrulandı")
        return True

    def _row(self):
        return next((r for r in self.state["rows"] if r.get("id") == "computer-use"), {})

    def _binary(self, version):
        if version not in DIGESTS:
            raise ValueError("İkili bu Yaver sürümüyle doğrulanmış listede bulunmuyor.")
        if self.root.is_symlink() or (self.root / version).is_symlink():
            raise ValueError("Yönetilen ikili dizini simgesel bağlantı olamaz.")
        return self.root / version / "computer-use-linux"

    def _check_binary(self, version, path):
        if binary_digest(path) != DIGESTS[version] or not os.access(path, os.X_OK):
            raise ValueError("İkili özeti veya çalıştırma izni eşleşmedi.")
        self._check_ownership(path)

    @staticmethod
    def _check_ownership(path):
        pacman = shutil.which("pacman")
        if pacman and command(pacman, "-Qoq", "--", str(path)):
            raise ValueError("Paket yöneticisinin sahip olduğu dosya kullanılamaz.")

    def prepare(self, row):
        tag = row.get("available")
        if row.get("stale") or tag not in DIGESTS or row.get("digest") != DIGESTS[tag]:
            raise ValueError("Sürümün uyumluluğu ve resmî SHA-256 özeti doğrulanmadı.")
        if platform.machine() != "x86_64":
            raise ValueError("Bu mimari için doğrulanmış ikili yok.")
        path = self._binary(tag)
        if not path.exists():
            url = row.get("asset")
            if url != f"https://github.com/agent-sh/computer-use-linux/releases/download/{tag}/{ASSET}":
                raise ValueError("Kurulum için doğrulanmış resmî dosya yok.")
            path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
            fd, name = tempfile.mkstemp(dir=path.parent, prefix=".staged-")
            staging = Path(name)
            try:
                with os.fdopen(fd, "wb") as stream:
                    stream.write(self.reader(url, limit=45 * 1024 * 1024))
                    stream.flush()
                    os.fsync(stream.fileno())
                staging.chmod(0o700)
                self._check_binary(tag, staging)
                os.replace(staging, path)
            finally:
                staging.unlink(missing_ok=True)
        self._check_binary(tag, path)
        return tag, path

    def compare(self):
        row = self._row()
        old, old_path, _ = active_binary(self.root)
        new, new_path = self.prepare(row)
        if old == new:
            raise ValueError("Kurulu sürümle aynı aday; karşılaştırma için farklı bir sürüm gerekli.")
        self._check_binary(old, old_path)
        previous = row.get("comparison") or {}
        if (previous.get("old"), previous.get("new"), previous.get("method")) == (old, new, PERFORMANCE_METHOD):
            return previous
        measurements = paired_benchmark(lambda: self.tester(old_path), lambda: self.tester(new_path), idle=self.idle)
        report = dict(old=old, new=new, checked=utc(), **measurements,
                      scope="MCP başlatma, protokol, araç sözleşmesi ve kabuk sınırı",
                      quality="Fiziksel girdi ve model kalitesi bu deterministik testte ölçülmedi.")
        row["comparison"] = report
        self.save()
        return report

    def _record(self, **data):
        self.state["history"] = [dict(time=utc(), **data), *self.state["history"]][:60]
        self.save()

    def _backup(self, old, path):
        self._check_binary(old, path)
        if not self.root.is_dir() or self.root.is_symlink() or self.backups.is_symlink():
            raise ValueError("Yönetilen kurulum dizini geçersiz.")
        self.backups.mkdir(mode=0o700, exist_ok=True)
        folder = Path(tempfile.mkdtemp(prefix=old + "-", dir=self.backups))
        target = folder / "computer-use-linux"
        shutil.copy2(path, target)
        self._check_binary(old, target)
        summary = dict(version=old, sha256=DIGESTS[old], size=target.stat().st_size, created=utc(),
                       dependencies=self._row().get("dependencies", CATALOG[0].dependencies),
                       restore="SHA-256 doğrulamasından sonra bu sürümü current dosyasında atomik olarak etkinleştir.")
        write_file(folder / "manifest.json", json.dumps(summary, ensure_ascii=False) + "\n")
        self.tester(target)
        return folder

    def backup_list(self):
        items = []
        if not self.backups.is_dir():
            return items
        for path in self.backups.iterdir():
            if path.is_symlink() or not path.is_dir():
                continue
            manifest = load_json(path / "manifest.json", {})
            tag = manifest.get("version")
            if tag not in DIGESTS or manifest.get("sha256") != DIGESTS[tag]:
                continue
            binary = path / "computer-use-linux"
            if binary.is_file() and not binary.is_symlink():
                items.append({**manifest, "name": path.name, "size": binary.stat().st_size})
        return sorted(items, key=lambda item: (item["created"], item["name"]), reverse=True)

    def prune(self):
        with DesktopInputLease():
            backups = self.backup_list()
            retain = max(1, min(12, int(self.policies["retention"])))
            protected = next((h.get("backup") for h in self.state["history"]
                              if h.get("backup") and h.get("outcome") in {"Güncellendi", "Geri dönüldü"}), None)
            for item in backups[retain:]:
                if item["name"] != protected:
                    shutil.rmtree(self.backups / item["name"])
            return self.backup_list()

    def _restore_binary(self, version, source):
        self._check_binary(version, source)
        destination = self._binary(version)
        try:
            self._check_binary(version, destination)
            return destination
        except (ValueError, OSError):
            if destination.is_symlink():
                raise ValueError("Geri yükleme hedefi simgesel bağlantı olamaz.")
            self._check_ownership(destination)
        destination.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        fd, name = tempfile.mkstemp(dir=destination.parent)
        os.close(fd)
        temporary = Path(name)
        try:
            shutil.copy2(source, temporary)
            self._check_binary(version, temporary)
            with temporary.open("rb") as stream:
                os.fsync(stream.fileno())
            os.replace(temporary, destination)
        finally:
            temporary.unlink(missing_ok=True)
        return destination

    def _switch(self, new, new_path, *, action):
        with DesktopInputLease():
            if not self.idle():
                raise BlockingIOError("Etkin iş bitene kadar güncelleme bekliyor.")
            old, old_path, _ = active_binary(self.root)
            if old == new:
                raise ValueError("Bu sürüm zaten etkin.")
            self._check_binary(new, new_path)
            backup = self._backup(old, old_path)
            if not self.idle():
                raise BlockingIOError("Sürüm etkinleştirilmeden önce yeni iş başladı.")
            transaction = dict(old=old, new=new, backup=backup.name, action=action)
            write_file(self.journal, json.dumps(transaction) + "\n")
            try:
                write_file(self.root / "current", new + "\n")
                self.tester(new_path)
            except Exception as exc:
                # A failed activation never leaves an unverified binary selected.
                old_path = self._restore_binary(old, backup / "computer-use-linux")
                write_file(self.root / "current", old + "\n")
                self.tester(old_path)
                self._record(**transaction, outcome="Doğrulama başarısız; eski sürüm geri yüklendi",
                             error=type(exc).__name__)
                self.journal.unlink()
                raise ValueError("Aday doğrulanamadı. Önceki sürüm geri yüklendi ve doğrulandı.") from exc
            self._record(**transaction, outcome="Güncellendi" if action == "update" else "Geri dönüldü")
            self.journal.unlink()
            self._row().update(installed=new, status="Kurulum doğrulandı")
            self.save()
            self.prune()

    def first_install_available(self):
        """True only when no version was ever selected; an unreadable or damaged selector is not a fresh install."""
        return not os.path.lexists(self.root / "current") and platform.machine() == "x86_64"

    def install_first(self):
        """Fetch the newest build this Yaver version reviewed. Only an explicit user action calls this."""
        tag = max(DIGESTS, key=version_key)
        with DesktopInputLease():
            if not self.first_install_available():
                raise ValueError("Computer Use için daha önce seçilmiş bir sürüm var; ilk kurulum yapılmadı.")
            if not self.idle():
                raise BlockingIOError("Etkin iş bitene kadar kurulum bekliyor.")
            if self.root.is_symlink():
                raise ValueError("Yönetilen kurulum dizini geçersiz.")
            self.root.mkdir(parents=True, mode=0o700, exist_ok=True)
            _, path = self.prepare({"available": tag, "digest": DIGESTS[tag],
                                    "asset": f"https://github.com/agent-sh/computer-use-linux/releases/download/{tag}/{ASSET}"})
            self.tester(path)
            write_file(self.root / "current", tag + "\n")
            self._record(old="", new=tag, action="first_install", outcome="Kuruldu ve doğrulandı")
            self._row().update(installed=tag, status="Kurulum doğrulandı")
            self.save()
        return tag

    def install(self, *, automatic=False, accept_tradeoff=False):
        row = self._row()
        if automatic and (row.get("prerelease") or any(
                note.startswith(("Güvenlik", "Kritik", "Geriye uyumsuz", "Uyumluluk", "Portal"))
                for note in row.get("highlights", []))):
            raise ValueError("Bu sürüm açık kullanıcı onayı gerektirir.")
        if automatic and not self.policies["automatic"]:
            raise ValueError("Otomatik kurulum kapalı.")
        if version_key(row.get("available")) is None or version_key(row["available"]) <= version_key(active_binary(self.root)[0]):
            raise ValueError("Kurulu sürümden yeni ve uygun bir aday bulunamadı.")
        report = self.compare()
        performance_policy(report, row.get("highlights", []), accept_tradeoff=accept_tradeoff and not automatic)
        new, path = self.prepare(row)
        self._switch(new, path, action="update")

    def update_venv_component(self, component_id, *, automatic=False, post_verify=None, local_find_links=None, skip_digest_check=False):
        """Stage-3 transactional install for a single Yaver `.venv` component (backup + SHA-256 + smoke + rollback)."""
        row = next((r for r in self.state["rows"] if r.get("id") == component_id), None)
        if not row:
            raise ValueError(f"Bileşen bulunamadı: {component_id}")
        target_py = self._python_for_component(component_id)
        updater = self._updater_for_component(component_id)
        from .venv_updater import assess_venv_compatibility
        compat = assess_venv_compatibility(
            component_id,
            row.get("installed", ""),
            str(row.get("available", "")).removeprefix("v"),
            highlights=row.get("highlights"),
            prerelease=bool(row.get("prerelease")),
            python_exe=target_py,
        )
        if not compat.get("eligible") and local_find_links is None:
            raise ValueError(compat.get("reason_tr") or "Bu bileşen için uygun güncelleme yok.")
        if automatic and not compat.get("auto_eligible"):
            raise ValueError(f"{row.get('label', component_id)} otomatik kurulum yerine açık onay gerektirir.")
        if automatic and not self.policies.get("automatic"):
            raise ValueError("Otomatik güncelleme politikası kapalı.")
        old_ver = str(row.get("installed") or "")
        target_ver = str(row.get("available") or "").removeprefix("v")
        try:
            res = updater.update_component(
                component_id,
                target_ver,
                post_verify=post_verify,
                local_find_links=local_find_links,
                skip_digest_check=skip_digest_check,
            )
        except Exception as exc:
            self._record(
                component=row.get("label") or component_id,
                old=old_ver,
                new=target_ver,
                outcome="Güncelleme başarısız; eski sürüm korundu",
                error=str(exc)[:180],
            )
            self.save()
            raise
        row.update(
            installed=res["new"],
            status="Güncellendi ve doğrulandı" + (" (yeniden başlatma gerekir)" if res.get("restart_required") else ""),
            has_backup=True,
            restart_required=bool(res.get("restart_required")),
            compatibility=assess_venv_compatibility(
                component_id, res["new"], target_ver, python_exe=target_py
            ),
        )
        if res.get("comparison"):
            row["comparison"] = res["comparison"]
        self._record(
            component=row.get("label") or component_id,
            old=res["old"],
            new=res["new"],
            outcome=("Otomatik güncellendi" if automatic else "Güncellendi") + (" (yeniden başlatma gerekir)" if res.get("restart_required") else ""),
            backup=res.get("backup_id", ""),
        )
        self.save()
        return res

    def rollback_venv_component(self, component_id):
        """Restore a `.venv` or separate-venv component from its latest verified local wheel backup."""
        row = next((r for r in self.state["rows"] if r.get("id") == component_id), None)
        old_ver = str((row or {}).get("installed") or "")
        target_py = self._python_for_component(component_id)
        updater = self._updater_for_component(component_id)
        res = updater.rollback_component(component_id)
        restored_ver = res["restored"].get(component_id) or next(iter(res["restored"].values()), "")
        if row is not None and restored_ver:
            from .venv_updater import assess_venv_compatibility
            row.update(
                installed=restored_ver,
                status="Yeni sürüm var" if version_key(row.get("available")) and version_key(restored_ver) and version_key(row["available"]) > version_key(restored_ver) else "Önceki sürüme geri dönüldü",
                has_backup=bool(updater.list_backups(component_id)),
                restart_required=bool(res.get("restart_required")),
                compatibility=assess_venv_compatibility(
                    component_id, restored_ver, str(row.get("available", "")).removeprefix("v"), python_exe=target_py
                ),
            )
        self._record(
            component=(row or {}).get("label") or component_id,
            old=old_ver,
            new=restored_ver,
            outcome="Geri dönüldü" + (" (yeniden başlatma gerekir)" if res.get("restart_required") else ""),
            backup=res.get("backup_id", ""),
        )
        self.save()
        return res

    def update_eligible_venv_components(self, *, automatic=False):
        """Bulk-update all eligible (or low-risk auto-eligible) `.venv` components safely one by one."""
        updated, failed = [], []
        for row in list(self.state["rows"]):
            cid = row.get("id")
            compat = row.get("compatibility") or {}
            if not row.get("venv_managed"):
                continue
            if automatic and not compat.get("auto_eligible"):
                continue
            if not automatic and not compat.get("eligible"):
                continue
            if not self.idle():
                break
            try:
                res = self.update_venv_component(cid, automatic=automatic)
                updated.append({"id": cid, "old": res["old"], "new": res["new"]})
            except Exception as exc:
                failed.append({"id": cid, "error": str(exc)})
        return {"updated": updated, "failed": failed}

    def restore(self):
        old, _, _ = active_binary(self.root)
        item = next((b for b in self.backup_list() if b["version"] != old), None)
        if not item:
            raise ValueError("Önceki sürümün doğrulanabilir yedeği bulunamadı.")
        version = item["version"]
        binary = self.backups / item["name"] / "computer-use-linux"
        destination = self._restore_binary(version, binary)
        self.tester(destination)
        self._switch(version, destination, action="rollback")

    def reconcile(self):
        if not self.journal.is_file():
            return
        with DesktopInputLease():
            if not self.journal.is_file():
                return
            data = load_json(self.journal, {})
            old = data.get("old")
            path = self._binary(old)
            try:
                self._check_binary(old, path)
            except (ValueError, OSError):
                item = next((item for item in self.backup_list()
                             if item["name"] == data.get("backup") and item["version"] == old), None)
                if not item:
                    raise
                path = self._restore_binary(old, self.backups / item["name"] / "computer-use-linux")
            write_file(self.root / "current", old + "\n")
            self.tester(path)
            self._record(**data, outcome="Yarım kalan işlem geri alındı")
            self.journal.unlink()

    def verify_installed_update(self):
        last = next((entry for entry in self.state["history"]
                     if entry.get("component", "Computer Use") == "Computer Use"
                     and entry.get("outcome") in {"Güncellendi", "Geri dönüldü", "Başlangıçta geri dönüldü"}), None)
        if not last or last["outcome"] == "Başlangıçta geri dönüldü":
            return "Doğrulanacak son etkinleştirme yok."
        with DesktopInputLease():
            if not self.idle():
                raise BlockingIOError("Başlangıç doğrulaması etkin iş bitince yapılacak.")
            version, path, _ = active_binary(self.root)
            if version != last.get("new"):
                return "Bu profilin son işlemi artık etkin sürüm değil."
            try:
                self._check_binary(version, path)
                self.tester(path)
            except (ValueError, OSError, KeyError, RuntimeError):
                if not self.policies["rollback"]:
                    return "Etkin sürüm doğrulanamadı. Başlangıçta otomatik geri dönüş kapalı."
                old = last.get("old")
                backup_name = last.get("backup")
                backup = next((b for b in self.backup_list()
                               if b["name"] == backup_name and b["version"] == old), None)
                if not backup:
                    raise ValueError("Başlangıç doğrulaması başarısız ve geri dönüş yedeği bulunamadı.")
                source = self.backups / backup_name / "computer-use-linux"
                previous = self._restore_binary(old, source)
                self.tester(previous)
                write_file(self.root / "current", old + "\n")
                self._record(old=version, new=old, backup=backup_name, action="startup",
                             outcome="Başlangıçta geri dönüldü")
                self._row().update(installed=old, status="Başlangıç doğrulamasında geri dönüldü")
                self.save()
                return "Başlangıç doğrulaması başarısız. Önceki sürüm geri yüklendi ve doğrulandı."
        return "Son kurulan sürüm başlangıçta yeniden doğrulandı."
