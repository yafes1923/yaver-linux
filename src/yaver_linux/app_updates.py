"""Yaver Linux — GitHub Releases tabanlı, imzalı ve güvenli uygulama güncelleme sistemi.

Temel ilkeler:
- Sistem (pacman) ve bileşen (`ComponentUpdates`) güncellemelerinden tamamen ayrıdır.
- Yalnızca yayınlanmış kararlı sürümleri (`X.Y.Z`) değerlendirir; her `main` commit'ini
  veya ön sürümü güncelleme olarak sunmaz.
- Normal, Önemli ve Zorunlu güncelleme türlerini destekler.
- Zorunlu güncelleme YALNIZCA güncelleme sunucusundan bağımsız güven köküyle Ed25519
  imzası doğrulanmış manifesto ile belirlenir.
- İnternet yokken veya GitHub erişilemiyorken kullanıcıyı uygulamadan asla kilitlemez;
  güvenli kurtarma ve geri alma erişimini her koşulda korur.
- Aktif görev çalışırken güncelleme başlatmaz.
- Hesapları, ayarları, hafızayı, öğrenme verilerini ve kullanıcı dosyalarını kesinlikle korur.
- Başarısız veya yarıda kesilen güncellemede otomatik güvenli geri dönüş yapar.
- Bilgisayarı asla yeniden başlatmaz; yalnız Yaver uygulamasını yeniden başlatır.
"""
from __future__ import annotations
from .paths import is_source_checkout, project_root

import base64
from contextlib import contextmanager
from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
import fcntl
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tarfile
import tempfile
import threading
import time
from typing import Any, Callable, Mapping
from urllib.error import URLError
from urllib.parse import urlparse
from urllib.request import Request

from . import __version__ as APP_VERSION
from .checked_fetch import open_checked
from .release_trust_root import (
    TRUSTED_RELEASE_PUBLIC_KEYS,
    sha256_file,
    verify_manifest_signature,
)

GITHUB_REPO = "yafes1923/yaver-linux"
GITHUB_LATEST_RELEASE_URL = f"https://api.github.com/repos/{GITHUB_REPO}/releases/latest"
GITHUB_RELEASES_PAGE_URL = f"https://github.com/{GITHUB_REPO}/releases"
MANIFEST_ASSET_NAME = "yaver-release-manifest.json"
MANIFEST_SIG_ASSET_NAME = "yaver-release-manifest.json.sig"
APP_UPDATE_NOTIFICATION_REPLACE_KEY = "yaver-app-update"
DEFAULT_UPDATE_CHECK_INTERVAL_SECONDS = 6 * 3600

ALLOWED_RELEASE_HOSTS = frozenset({
    "api.github.com",
    "github.com",
    "objects.githubusercontent.com",
    "release-assets.githubusercontent.com",
    "raw.githubusercontent.com",
})

MAX_MANIFEST_BYTES = 512 * 1024        # 512 KiB
MAX_SIGNATURE_BYTES = 8 * 1024         # 8 KiB
MAX_ARCHIVE_BYTES = 250 * 1024 * 1024  # 250 MiB

_SEMVER_RE = re.compile(
    r"^v?(?P<major>0|[1-9]\d*)\.(?P<minor>0|[1-9]\d*)\.(?P<patch>0|[1-9]\d*)"
    r"(?:-(?P<pre>[0-9A-Za-z.-]+))?(?:\+[0-9A-Za-z.-]+)?$"
)

UPDATE_LEVEL_LABELS_TR = {
    "normal": "Normal Güncelleme",
    "important": "Önemli Güncelleme",
    "mandatory": "Zorunlu Güncelleme",
}

# Kullanıcı verilerini içeren ve güncelleme/geri alma sırasında ASLA dokunulmayacak yollar.
PROTECTED_USER_PATHS = frozenset({
    ".runtime",
    ".models",
    ".playwright-browsers",
    ".dev",
    ".git",
    ".venv",
    ".tools",
})

# Uygulama güncellemesi sırasında yedeklenip atomik güncellenecek proje kök girdileri.
MANAGED_APP_ENTRIES = (
    "src",
    "rust",
    "assets",
    "tools",
    "packaging",
    "docs",
    "pyproject.toml",
    "MANIFEST.in",
    "lib_yaver_paths.sh",
    "kur.sh",
    "kaldir.sh",
    "install.sh",
    "uninstall.sh",
    "yaver",
    "README.md",
    "CHANGELOG.md",
    "SUPPORT.md",
    "SECURITY.md",
    "CONTRIBUTING.md",
    "ARCHITECTURE.md",
    "REQUIREMENTS.md",
    "LICENSE",
    "THIRD_PARTY_NOTICES.md",
)

# İmzalı manifestodaki arşiv adı yalnız düz bir dosya adı olabilir (yol/ayraç içeremez).
_ARCHIVE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]{0,159}\.tar\.gz$")

WHEEL_INSTALL_GUIDANCE_TR = (
    "Yaver Linux bu bilgisayarda pip/wheel veya dağıtım paketi olarak kurulu. Uygulama içi "
    "güncelleyici, paket yöneticisinin dosyalarını (site-packages) bozmamak için kaynak ağacı "
    "yazmaz; bu nedenle kurulum güvenle durduruldu. Güncellemek için kurduğunuz yolu kullanın: "
    "pipx ile kurduysanız `pipx upgrade yaver-linux`, sanal ortama pip ile kurduysanız "
    "`python -m pip install --upgrade yaver-linux`, dağıtım paketiyle kurduysanız paket "
    "yöneticinizin güncelleme komutu. Hesaplarınız, ayarlarınız, öğrenme ve sohbet verileriniz "
    "(.runtime) paketten ayrı tutulur ve korunur."
)


# Dosyalar değişirken duran işaret: süreç ölürse `yaver` başlatıcısı bir sonraki açılışta yedeğe döner.
PENDING_MARKER = ".yaver-update-pending"
DEFER_HOURS = 24

# Güncelleme öncesindeki Python paketleri; sanal ortamın içinde, çünkü sabit bağ yalnız aynı diskte kurulur.
PACKAGE_BACKUPS = ".yaver-yedek"
PACKAGES_LEFT_TR = " Python paketleri önceki hâline döndürülemedi; Yaver açılmazsa uçbirimde çalıştırın: {}/kur.sh --geri-al"

RESCUE_WAIT_S = 30.0
# Kurtarmayı, yedekteki eski sürüm değil, bunu bilen sürümün kendi kodu yapar.
RESCUE_DIR = "kurtarici"
RESCUE_MODULES = ("__init__.py", "app_updates.py", "checked_fetch.py", "paths.py", "release_trust_root.py")

NOTE_SECTIONS_TR = (
    ("Güvenlik iyileştirmeleri", {"güvenlik", "güvenlik iyileştirmeleri", "güvenlik düzeltmeleri", "security", "security fixes"}),
    ("Hata düzeltmeleri", {"düzeltmeler", "düzeltilenler", "hata düzeltmeleri", "düzeltilen hatalar", "fixes", "bug fixes", "fixed"}),
    ("Yeni özellikler", {"yeni", "yenilikler", "yeni özellikler", "özellikler", "eklenenler", "eklenen özellikler", "features",
                         "new features", "added"}),
)


class UpdateInProgress(RuntimeError):
    """Başka bir Yaver süreci şu anda güncelliyor ya da geri alıyor."""


def _note_heading(line: str) -> tuple[int, str] | None:
    level = len(line) - len(line.lstrip("#"))
    if not 1 <= level <= 6 or not line[level:level + 1].isspace():
        return None
    return level, line[level:].strip().rstrip("#").rstrip()


def _note_rank(name: str) -> int:
    # "FIXES" İngilizce, "YENİLİKLER" Türkçe küçülür; ikisi de denenir.
    forms = {name.replace("İ", "i").lower().rstrip(":"), name.replace("İ", "i").replace("I", "ı").lower().rstrip(":")}
    return next((i for i, (_, names) in enumerate(NOTE_SECTIONS_TR) if forms & names), len(NOTE_SECTIONS_TR))


def format_notes_tr(notes: str) -> str:
    """Bilinen başlıkları güvenlik, düzeltme, yenilik sırasına koyar; tanımadığı hiçbir şeyi silmez ya da yeniden adlandırmaz."""
    text = str(notes or "").strip()
    other = len(NOTE_SECTIONS_TR)
    groups: list[tuple[int, int, str, list[str]]] = [(-1, 0, "", [])]  # sıra, başlık düzeyi, ad, satırlar
    fenced = False
    for line in text.splitlines():
        fenced ^= line.lstrip().startswith("```")
        heading = None if fenced else _note_heading(line)
        if heading is None:
            if line.strip():
                body = line.rstrip()
                bare = body.lstrip()
                groups[-1][3].append(f"• {bare[2:].strip()}" if bare[:2] in ("- ", "* ") else body)
            continue
        level, name = heading
        rank, (_, last_level, _, lines) = _note_rank(name), groups[-1]
        if last_level and level > last_level and rank == other:
            lines.append(name)  # alt başlık üst başlığının altında kalır
            continue
        if rank == other and all(g[0] == -1 for g in groups):
            rank = -1  # ilk bilinen bölümden önceki başlık (sürüm adı, uyarı) en üstte kalır
        groups.append((rank, level, NOTE_SECTIONS_TR[rank][0] if 0 <= rank < other else name, []))
    if len(groups) == 1:
        return text
    return "\n\n".join("\n".join(([name] if name else []) + lines)
                       for _, _, name, lines in sorted(groups, key=lambda g: g[0]) if name or lines)


def note_points(notes: str, limit: int = 3) -> list[str]:
    """Sürüm notunun ilk kısa maddeleri; madde yoksa ilk cümlesi."""
    lines = [re.sub(r"[*_`]|https?://\S+", "", ln).strip() for ln in format_notes_tr(notes).splitlines()]
    points = [ln[2:].strip() for ln in lines if ln.startswith("• ") and len(ln) > 3]
    plain = [ln for ln in lines if ln and not ln.startswith("#") and _note_heading(ln) is None]
    return points[:limit] or plain[:1]


def size_text(size: int) -> str:
    return f"{size / 1_000_000:.1f} MB".replace(".", ",") if size >= 100_000 else f"{max(1, size // 1000)} KB" if size > 0 else ""


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def parse_semver(version: str) -> tuple[int, int, int, str] | None:
    m = _SEMVER_RE.match(str(version or "").strip())
    if not m:
        return None
    return (
        int(m.group("major")),
        int(m.group("minor")),
        int(m.group("patch")),
        str(m.group("pre") or ""),
    )


def is_stable_semver(version: str) -> bool:
    parsed = parse_semver(version)
    return bool(parsed is not None and not parsed[3])


def manifest_expired(manifest: Mapping[str, Any]) -> bool:
    """Signed end date passed or unreadable: an old release must not be served as the newest one forever."""
    if "expires_at" not in manifest:
        return False
    try:
        return datetime.fromisoformat(manifest["expires_at"]) <= datetime.now(timezone.utc)
    except (TypeError, ValueError):
        return True


def is_newer_stable(candidate: str, current: str) -> bool:
    cand = parse_semver(candidate)
    curr = parse_semver(current)
    if cand is None or curr is None:
        return False
    if cand[3]:
        # Ön sürümler kararlı güncelleme kanalına dağıtılmaz.
        return False
    return cand[:3] > curr[:3]


@dataclass
class AppReleaseInfo:
    current_version: str = APP_VERSION
    available_version: str = ""
    update_available: bool = False
    level: str = "normal"  # "normal" | "important" | "mandatory"
    level_label_tr: str = "Normal Güncelleme"
    published_at: str = ""
    notes_tr: str = ""
    release_url: str = GITHUB_RELEASES_PAGE_URL
    archive_name: str = ""
    archive_url: str = ""
    archive_sha256: str = ""
    archive_size: int = 0
    manifest_url: str = ""
    signature_url: str = ""
    sbom_url: str = ""
    key_id: str = ""
    signature_verified: bool = False
    mandatory_verified: bool = False
    offline: bool = False
    checked_at: str = ""
    error: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class AppUpdateResult:
    ok: bool
    rolled_back: bool = False
    previous_version: str = ""
    new_version: str = ""
    backup_dir: str = ""
    restart_required: bool = False
    message_tr: str = ""
    error: str = ""

    @property
    def old_version(self) -> str:
        """Merkezi bileşen güncelleme köprüsüyle uyumluluk adı (``previous_version``)."""
        return self.previous_version


def _validate_download_url(url: str, *, allow_local_test_urls: bool = False) -> str:
    parsed = urlparse(str(url or "").strip())
    if allow_local_test_urls and parsed.scheme in ("http", "https", "file"):
        if parsed.scheme in ("http", "https") and parsed.hostname in ("127.0.0.1", "localhost", "::1"):
            return url
        if parsed.scheme == "file":
            return url
    if parsed.scheme != "https" or parsed.hostname not in ALLOWED_RELEASE_HOSTS:
        raise ValueError(f"Güncelleme indirme adresi güvenilir kaynak listesinde değil: {parsed.hostname or url}")
    return url


def _default_fetch_bytes(
    url: str,
    *,
    limit: int = MAX_MANIFEST_BYTES,
    timeout: float = 10.0,
    allow_local_test_urls: bool = False,
) -> bytes:
    safe = _validate_download_url(url, allow_local_test_urls=allow_local_test_urls)
    req = Request(
        safe,
        headers={
            "User-Agent": f"Yaver-Linux/{APP_VERSION} (app-updater)",
            "Accept": "application/vnd.github+json, application/octet-stream, application/json",
        },
    )
    with open_checked(req, lambda u: _validate_download_url(u, allow_local_test_urls=allow_local_test_urls), timeout=timeout) as resp:
        data = resp.read(limit + 1)
    if len(data) > limit:
        raise ValueError("Güncelleme kaynağı boyut sınırını aştı.")
    return data


def _default_download_file(
    url: str,
    dest: Path,
    *,
    max_bytes: int = MAX_ARCHIVE_BYTES,
    timeout: float = 20.0,
    allow_local_test_urls: bool = False,
    progress_cb: Callable[[int, int], None] | None = None,
    cancel_event: threading.Event | None = None,
) -> int:
    safe = _validate_download_url(url, allow_local_test_urls=allow_local_test_urls)
    req = Request(
        safe,
        headers={"User-Agent": f"Yaver-Linux/{APP_VERSION} (app-updater)"},
    )
    total = 0
    downloaded = 0
    with open_checked(req, lambda u: _validate_download_url(u, allow_local_test_urls=allow_local_test_urls), timeout=timeout) as resp:
        cl = resp.headers.get("Content-Length")
        if cl and cl.isdigit():
            total = int(cl)
            if total > max_bytes:
                raise ValueError("Güncelleme paketi izin verilen maksimum boyutu aşıyor.")
        with dest.open("wb") as fh:
            while True:
                if cancel_event is not None and cancel_event.is_set():
                    raise InterruptedError("Güncelleme indirme işlemi kullanıcı tarafından iptal edildi.")
                chunk = resp.read(65536)
                if not chunk:
                    break
                downloaded += len(chunk)
                if downloaded > max_bytes:
                    raise ValueError("Güncelleme paketi boyut sınırını aştı.")
                fh.write(chunk)
                if progress_cb is not None:
                    progress_cb(downloaded, total)
    if total and downloaded != total:
        raise ValueError(
            f"Güncelleme paketi yarım indirildi ({downloaded}/{total} bayt); hiçbir dosya değiştirilmedi."
        )
    return downloaded


def _safe_extract_tarball(archive_path: Path, dest_dir: Path) -> Path:
    """Path traversal, symlink/hardlink ve cihaz düğümü saldırılarına karşı güvenli tar.gz çıkarımı."""
    dest_resolved = dest_dir.resolve()
    with tarfile.open(archive_path, "r:gz") as tf:
        members = tf.getmembers()
        if not members or len(members) > 20_000:
            raise ValueError("Güncelleme arşivi boş veya dosya sayısı sınırını aşıyor.")
        total_uncompressed = 0
        for member in members:
            name = member.name
            if not name or name.startswith("/") or ".." in Path(name).parts:
                raise ValueError(f"Arşivde güvensiz dosya yolu saptandı: {name}")
            if member.issym() or member.islnk() or member.isdev():
                raise ValueError(f"Arşivde izin verilmeyen sembolik bağlantı/özel düğüm var: {name}")
            target = (dest_resolved / name).resolve()
            try:
                target.relative_to(dest_resolved)
            except ValueError as exc:
                raise ValueError(f"Arşiv hedef dizin dışına taşmaya çalışıyor: {name}") from exc
            total_uncompressed += max(0, int(member.size))
            if total_uncompressed > 600 * 1024 * 1024:
                raise ValueError("Açılan arşiv toplam boyut sınırını aşıyor.")
        for member in members:
            if member.isdir():
                (dest_resolved / member.name).mkdir(parents=True, exist_ok=True)
            elif member.isfile():
                out_path = dest_resolved / member.name
                out_path.parent.mkdir(parents=True, exist_ok=True)
                src = tf.extractfile(member)
                if src is None:
                    continue
                with src, out_path.open("wb") as dst:
                    shutil.copyfileobj(src, dst)
                mode = member.mode & 0o755
                if mode:
                    os.chmod(out_path, mode)

    # Eğer tüm dosyalar tek bir üst klasör (ör. yaver-linux-0.2.0/) altındaysa onu kök olarak seç.
    top_entries = [p for p in dest_resolved.iterdir() if p.name != "__MACOSX"]
    if len(top_entries) == 1 and top_entries[0].is_dir() and (top_entries[0] / "pyproject.toml").is_file():
        return top_entries[0]
    return dest_resolved


def _read_version_from_source_tree(root: Path) -> str:
    init_py = root / "src" / "yaver_linux" / "__init__.py"
    if init_py.is_file():
        m = re.search(r'__version__\s*=\s*["\']([^"\']+)["\']', init_py.read_text(encoding="utf-8"))
        if m:
            return m.group(1).strip()
    pyproject = root / "pyproject.toml"
    if pyproject.is_file():
        m = re.search(r'^version\s*=\s*["\']([^"\']+)["\']', pyproject.read_text(encoding="utf-8"), re.M)
        if m:
            return m.group(1).strip()
    return ""


def _site_packages(venv: Path) -> Path:
    return venv / "lib" / f"python{sys.version_info[0]}.{sys.version_info[1]}" / "site-packages"


def _link_tree(src: Path, dst: Path) -> None:
    """Sabit bağla kopyalar: yer kaplamaz. pip ve uv dosyayı yerinde değiştirmez, silip yenisini koyar; yedek bozulmaz."""
    def link(a: str, b: str) -> None:
        try:
            os.link(a, b)
        except OSError:  # bağ kurulamayan disk
            shutil.copy2(a, b)

    shutil.copytree(src, dst, symlinks=True, copy_function=link)


def _lock_files(root: Path) -> dict[str, bytes]:
    return {p.name: p.read_bytes() for p in (root / "packaging" / "kilit").glob("*.txt")}


class AppUpdateManager:
    """Yaver Linux uygulama sürüm denetimi, imza doğrulaması, yedekleme, kurulum ve geri alma yöneticisi."""

    def __init__(
        self,
        *,
        app_root: Path | None = None,
        state_dir: Path | None = None,
        current_version: str | None = None,
        release_api_url: str = GITHUB_LATEST_RELEASE_URL,
        trusted_public_keys: Mapping[str, str] | None = None,
        allow_local_test_urls: bool = False,
        fetch_bytes_fn: Callable[..., bytes] | None = None,
        download_file_fn: Callable[..., int] | None = None,
        post_install_hook: Callable[[Path, str], None] | None = None,
        run_kur_sh: bool = True,
    ) -> None:
        self._app_root_explicit = app_root is not None
        self.app_root = Path(app_root).resolve() if app_root is not None else project_root()
        # Yaver başka bir sanal ortamdan açıldıysa kur.sh da onu güncellemeli.
        own_venv = app_root is None and sys.prefix != sys.base_prefix
        self.venv = Path(sys.prefix) if own_venv else self.app_root / ".venv"
        self._package_note = ""
        default_state = Path(os.environ.get("XDG_STATE_HOME", str(Path.home() / ".local" / "state"))) / "yaver-linux"
        self.state_dir = Path(state_dir).resolve() if state_dir is not None else default_state
        self.state_dir.mkdir(parents=True, exist_ok=True, mode=0o700)
        self.state_path = self.state_dir / "app-updates.json"
        self.backups_dir = self.state_dir / "app-update-backups"
        self.current_version = str(current_version or _read_version_from_source_tree(self.app_root) or APP_VERSION)
        self.release_api_url = str(release_api_url or GITHUB_LATEST_RELEASE_URL)
        self.trusted_public_keys = (
            dict(TRUSTED_RELEASE_PUBLIC_KEYS)
            if trusted_public_keys is None
            else dict(trusted_public_keys)
        )
        self.allow_local_test_urls = bool(allow_local_test_urls)
        self._fetch_bytes = fetch_bytes_fn or _default_fetch_bytes
        self._download_file = download_file_fn or _default_download_file
        self._post_install_hook = post_install_hook
        self.run_kur_sh = bool(run_kur_sh)
        self._lock = threading.RLock()
        self.state = self._load_state()

    def _load_state(self) -> dict[str, Any]:
        default = {
            "last_check": {},
            "history": [],
            "last_backup": {},
            "dismissed_version": "",
            "notified_version": "",
        }
        try:
            if self.state_path.is_file():
                data = json.loads(self.state_path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    # Türü bozuk alan varsayılanda kalır.
                    default.update({k: v for k, v in data.items() if k not in default or isinstance(v, type(default[k]))})
                    default["history"] = [row for row in default["history"] if isinstance(row, dict)]
        except Exception:
            pass
        return default

    def _save_state(self) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
        tmp = self.state_path.with_suffix(".tmp")
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            json.dump(self.state, fh, ensure_ascii=False, indent=2)
            fh.flush()
            os.fsync(fh.fileno())
        tmp.replace(self.state_path)

    def _append_history(self, entry: dict[str, Any]) -> None:
        hist = list(self.state.get("history") or [])
        hist.insert(0, dict(entry, timestamp=utc_now_iso()))
        self.state["history"] = hist[:40]
        self._save_state()

    @property
    def last_release_info(self) -> AppReleaseInfo:
        raw = self.state.get("last_check")
        if isinstance(raw, dict) and raw:
            valid = {k: v for k, v in raw.items() if k in AppReleaseInfo.__dataclass_fields__}
            info = AppReleaseInfo(**valid)
            info.current_version = self.current_version
            return info
        return AppReleaseInfo(current_version=self.current_version)

    @property
    def is_mandatory_restriction_active(self) -> bool:
        """Zorunlu güncelleme kısıtlaması YALNIZCA imzası doğrulanmış canlı zorunlu sürümde aktiftir.

        İnternet yokken veya doğrulanmamış manifestoda ASLA kilitleme yapmaz.
        """
        info = self.last_release_info
        if info.offline:
            return False
        return bool(
            info.update_available
            and info.signature_verified
            and info.mandatory_verified
            and info.level == "mandatory"
            and is_newer_stable(info.available_version, self.current_version)
        )

    @contextmanager
    def _exclusive(self, wait: float = 0.0):
        """Aynı kurulumu iki süreç birden değiştiremez. Klasörün kendisi kilitlenir; geride dosya kalmaz."""
        fd = os.open(self.app_root, os.O_RDONLY | os.O_DIRECTORY | os.O_CLOEXEC)
        try:
            end = time.monotonic() + wait
            while True:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    break
                except BlockingIOError as exc:
                    if time.monotonic() >= end:
                        raise UpdateInProgress("Yaver şu anda güncelleniyor. Birkaç dakika sonra yeniden deneyin.") from exc
                    time.sleep(0.1)
            yield fd
        finally:
            os.close(fd)

    def _mark_pending(self, backup_dir: Path, target: str) -> None:
        try:
            self._write_pending(backup_dir, target)
        except BaseException:
            # Dosyalara henüz dokunulmadı: sağlam uygulama yarım sayılmaz.
            (self.app_root / PENDING_MARKER).unlink(missing_ok=True)
            raise

    def _write_pending(self, backup_dir: Path, target: str) -> None:
        rescue = backup_dir / RESCUE_DIR / "yaver_linux"
        shutil.rmtree(rescue, ignore_errors=True)
        rescue.mkdir(parents=True, mode=0o700)
        for name in RESCUE_MODULES:
            shutil.copyfile(Path(__file__).with_name(name), rescue / name)
        os.sync()  # işaret diske yazıldıysa dayandığı yedek de yazılmış olsun
        marker = self.app_root / PENDING_MARKER
        tmp = self.app_root / f"{PENDING_MARKER}.tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            # Diskteki sürüm yazılır; bellekteki, Yaver açıkken dışarıdan güncellenmişse eskidir.
            fh.write(f"{backup_dir}\n{_read_version_from_source_tree(self.app_root)}\n{target}\n")
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, marker)
        self._sync_root()

    def _clear_pending(self) -> None:
        os.sync()
        (self.app_root / PENDING_MARKER).unlink(missing_ok=True)
        self._sync_root()

    def _sync_root(self) -> None:
        fd = os.open(self.app_root, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)

    def recover_interrupted_update(self) -> str:
        """Yarım kalan güncellemeyi ya da geri dönüşü yedekten tamamlar; yapılacak iş yoksa boş döner."""
        with self._lock, self._exclusive(RESCUE_WAIT_S):
            try:
                lines = (self.app_root / PENDING_MARKER).read_text(encoding="utf-8").splitlines()
            except FileNotFoundError:
                return ""  # beklerken başka bir Yaver kurtardı
            backup_dir = Path(lines[0])
            broken = _read_version_from_source_tree(self.app_root)
            if broken and len(lines) >= 3 and all(lines[1:3]) and broken not in lines[1:3]:
                # Kullanıcı elle başka bir sürüm koymuş; eskisi üzerine yazılmaz.
                self._clear_pending()
                self._append_history({"action": "manual_repair", "ok": True, "to_version": broken})
                return ""
            restored = self._restore_from_backup(backup_dir)
            self._append_history({"action": "interrupted_restored", "ok": True, "from_version": broken,
                                  "to_version": restored, "backup_dir": str(backup_dir)})
            return restored

    def has_rollback_backup(self) -> bool:
        bk = self.state.get("last_backup") or {}
        bdir = Path(str(bk.get("backup_dir") or ""))
        return bool(bdir and bdir.is_dir() and (bdir / "backup-meta.json").is_file())

    def last_backup_version(self) -> str:
        bk = self.state.get("last_backup") or {}
        return str(bk.get("previous_version") or "")

    def dismiss_version(self, version: str) -> None:
        """Bildirimi `DEFER_HOURS` saat erteler; süre dolunca aynı sürüm yeniden gösterilir."""
        with self._lock:
            self.state["dismissed_version"] = str(version or "").strip()
            self.state["deferred_until"] = (datetime.now(timezone.utc) + timedelta(hours=DEFER_HOURS)).isoformat()
            self._save_state()

    def skip_version(self, version: str) -> None:
        """Kullanıcı bu sürümü istemiyor: daha yenisi çıkana kadar sorulmaz. Ayarlar'dan yine kurulabilir."""
        with self._lock:
            self.state["skipped_version"] = str(version or "").strip()
            self._save_state()

    def is_skipped(self, version: str) -> bool:
        return bool(version) and version == self.state.get("skipped_version") and not self.is_mandatory_restriction_active

    def is_deferred(self, version: str) -> bool:
        if self.is_skipped(version):
            return True
        if not version or version != self.state.get("dismissed_version") or self.is_mandatory_restriction_active:
            return False
        try:
            left = datetime.fromisoformat(str(self.state.get("deferred_until") or "")) - datetime.now(timezone.utc)
        except (TypeError, ValueError):
            return False
        # Saat geri alındıysa erteleme sonsuza uzamasın.
        return timedelta(0) < left <= timedelta(hours=DEFER_HOURS + 1)

    def is_check_due(
        self,
        interval_seconds: int = DEFAULT_UPDATE_CHECK_INTERVAL_SECONDS,
        *,
        now: datetime | None = None,
    ) -> bool:
        """Son başarılı veya başarısız denetimden bu yana yeterli süre geçip geçmediğini döndürür."""
        last = self.state.get("last_check")
        if not isinstance(last, dict):
            return True
        raw_ts = str(last.get("checked_at") or "").strip()
        if not raw_ts:
            return True
        try:
            checked_dt = datetime.fromisoformat(raw_ts.replace("Z", "+00:00"))
            if checked_dt.tzinfo is None:
                checked_dt = checked_dt.replace(tzinfo=timezone.utc)
        except ValueError:
            return True
        ref_now = now if now is not None else datetime.now(timezone.utc)
        if ref_now.tzinfo is None:
            ref_now = ref_now.replace(tzinfo=timezone.utc)
        return (ref_now - checked_dt).total_seconds() >= max(60, int(interval_seconds))

    def _format_update_notification(self, info: AppReleaseInfo) -> tuple[str, str]:
        """KDE bildirimi için kısa, anlaşılır sürüm başlığı ve yenilik özetini üretir."""
        title = f"Yaver Linux v{info.available_version} hazır"
        notes_line = ""
        for ln in str(info.notes_tr or "").splitlines():
            clean = re.sub(r"https?://\S+", "", ln).strip(" •-*`#\t")
            clean = re.sub(r"\s+", " ", clean)
            if clean:
                notes_line = clean
                break
        if len(notes_line) > 92:
            notes_line = notes_line[:89].rsplit(" ", 1)[0].rstrip(" ·,;-:") + "…"
        if notes_line:
            body = f"{notes_line}\nGüncelleme ekranını açmak için tıklayın."
        else:
            body = (
                f"v{self.current_version} → v{info.available_version} ({info.level_label_tr}).\n"
                "Güncelleme ekranını açmak için tıklayın."
            )
        return title, body

    def notify_available_update(
        self,
        info: AppReleaseInfo | None = None,
        *,
        send_fn: Callable[..., bool] | None = None,
    ) -> bool:
        """Yeni, imzası doğrulanmış kararlı sürüm için sürüm başına en fazla bir KDE bildirimi gönderir."""
        candidate = info if info is not None else self.last_release_info
        if (
            candidate.offline
            or not candidate.update_available
            or not candidate.signature_verified
            or not candidate.available_version
            or not is_newer_stable(candidate.available_version, self.current_version)
        ):
            return False
        with self._lock:
            if str(self.state.get("notified_version") or "").strip() == candidate.available_version:
                return False
            if self.is_skipped(candidate.available_version):
                return False
        title, body = self._format_update_notification(candidate)
        urgency = "critical" if (candidate.level == "mandatory" and candidate.mandatory_verified) else "normal"
        sender = send_fn
        if sender is None:
            from .desktop_notifications import send_desktop_notification
            sender = send_desktop_notification
        try:
            sent = bool(
                sender(
                    title,
                    body,
                    urgency=urgency,
                    category="jarvis.updates",
                    route_page="settings",
                    detail_id="app-update",
                    replace_key=APP_UPDATE_NOTIFICATION_REPLACE_KEY,
                )
            )
        except Exception:
            return False
        if sent:
            with self._lock:
                self.state["notified_version"] = candidate.available_version
                self._save_state()
        return sent

    def self_update_support(self) -> tuple[bool, str]:
        """Uygulama içi (kaynak ağacı) güncellemenin bu kurulumda güvenli olup olmadığını söyler.

        Yalnız ``./kur.sh`` ile kurulmuş kaynak deposunda (``pyproject.toml`` + ``src/yaver_linux``)
        desteklenir. Wheel/pip/dağıtım paketi kurulumunda site-packages veya veri kökü üzerine
        kaynak ağacı yazılmaz; Türkçe yol gösterilir.
        """
        root = self.app_root
        parts = {p.lower() for p in root.parts}
        if "site-packages" in parts or "dist-packages" in parts:
            return False, WHEEL_INSTALL_GUIDANCE_TR
        if not self._app_root_explicit and not os.environ.get("YAVER_HOME", "").strip() and not is_source_checkout():
            return False, WHEEL_INSTALL_GUIDANCE_TR
        if not (root / "pyproject.toml").is_file() or not (root / "src" / "yaver_linux" / "__init__.py").is_file():
            return False, WHEEL_INSTALL_GUIDANCE_TR
        return True, ""

    def _store_verified_manifest(self, manifest_bytes: bytes, sig_bytes: bytes, version: str) -> None:
        self.state["verified_manifest"] = {
            "version": version,
            "manifest_b64": base64.b64encode(manifest_bytes).decode("ascii"),
            "signature_b64": base64.b64encode(sig_bytes).decode("ascii"),
        }

    def _reverify_release_info(self, info: AppReleaseInfo) -> None:
        """Kurulumdan hemen önce imzalı manifestoyu güven köküyle YENİDEN doğrular.

        Durum dosyasındaki veya çağırandan gelen ``AppReleaseInfo`` alanlarına (SHA-256, dosya adı,
        sürüm) tek başına güvenilmez; bunlar imzalı manifestoyla birebir eşleşmelidir.
        """
        manifest_bytes = b""
        sig_bytes = b""
        stored = self.state.get("verified_manifest") or {}
        if isinstance(stored, dict) and str(stored.get("version") or "") == info.available_version:
            try:
                manifest_bytes = base64.b64decode(str(stored.get("manifest_b64") or ""), validate=True)
                sig_bytes = base64.b64decode(str(stored.get("signature_b64") or ""), validate=True)
            except Exception:
                manifest_bytes, sig_bytes = b"", b""
        if not manifest_bytes or not sig_bytes:
            if not info.manifest_url or not info.signature_url:
                raise ValueError("İmzalı sürüm manifestosu bulunamadı; kurulum güvenlik nedeniyle reddedildi.")
            manifest_bytes = self._fetch_bytes(
                info.manifest_url, limit=MAX_MANIFEST_BYTES, timeout=10.0,
                allow_local_test_urls=self.allow_local_test_urls,
            )
            sig_bytes = self._fetch_bytes(
                info.signature_url, limit=MAX_SIGNATURE_BYTES, timeout=10.0,
                allow_local_test_urls=self.allow_local_test_urls,
            )
        try:
            manifest = json.loads(manifest_bytes.decode("utf-8"))
        except Exception as exc:
            raise ValueError("İmzalı sürüm manifestosu çözümlenemedi; kurulum reddedildi.") from exc
        if not isinstance(manifest, dict):
            raise ValueError("İmzalı sürüm manifestosu geçersiz; kurulum reddedildi.")
        ok, detail = verify_manifest_signature(
            manifest_bytes, sig_bytes,
            key_id=str(manifest.get("key_id") or "").strip(),
            trusted_keys=self.trusted_public_keys,
        )
        if not ok:
            raise ValueError(f"Kurulum öncesi Ed25519 imza doğrulaması başarısız: {detail}")
        if manifest_expired(manifest):
            raise ValueError("İmzalı sürüm manifestosunun geçerlilik süresi dolmuş; kurulum reddedildi.")
        archive = manifest.get("archive") if isinstance(manifest.get("archive"), dict) else {}
        m_ver = str(manifest.get("version") or "").strip().lstrip("vV")
        m_name = str(archive.get("filename") or "").strip()
        m_sha = str(archive.get("sha256") or "").strip().lower()
        if (
            m_ver != info.available_version
            or m_name != info.archive_name
            or m_sha != str(info.archive_sha256 or "").lower()
            or not _ARCHIVE_NAME_RE.fullmatch(m_name)
            or not re.fullmatch(r"[0-9a-f]{64}", m_sha)
        ):
            raise ValueError(
                "Güncelleme bilgisi imzalı manifestoyla uyuşmuyor (sürüm, dosya adı veya SHA-256); kurulum reddedildi."
            )
        try:
            m_size = int(archive.get("size") or 0)
        except (TypeError, ValueError):
            m_size = 0
        if m_size and info.archive_size and m_size != int(info.archive_size):
            raise ValueError("Güncelleme paketi boyutu imzalı manifestoyla uyuşmuyor; kurulum reddedildi.")
        if m_size and not info.archive_size:
            info.archive_size = m_size

    def download_and_apply_update(self, release_info: AppReleaseInfo | None = None, **kwargs: Any) -> AppUpdateResult:
        """Merkezi bileşen güncelleme köprüsüyle uyumlu ad; ``install_update`` ile aynıdır."""
        return self.install_update(release_info, **kwargs)

    def check_for_updates(self, *, timeout: float = 8.0, allow_network: bool = True) -> AppReleaseInfo:
        """GitHub Releases üzerinde yeni kararlı ve imzalı sürümü denetler.

        Ağ erişilemezse çevrimdışı durum döndürür ve uygulamayı kilitlemez. Yalnız bildirir;
        hiçbir zaman kendiliğinden kurulum başlatmaz (kurulum kullanıcının açık onayıyla
        ``install_update`` üzerinden yapılır). ``allow_network=False`` son kaydı döndürür.
        """
        if not allow_network:
            return self.last_release_info
        checked_at = utc_now_iso()
        with self._lock:
            self.current_version = str(_read_version_from_source_tree(self.app_root) or self.current_version)

        try:
            raw = self._fetch_bytes(
                self.release_api_url,
                limit=MAX_MANIFEST_BYTES,
                timeout=timeout,
                allow_local_test_urls=self.allow_local_test_urls,
            )
            payload = json.loads(raw.decode("utf-8"))
        except (URLError, TimeoutError, OSError) as exc:
            info = AppReleaseInfo(
                current_version=self.current_version,
                offline=True,
                checked_at=checked_at,
                error=f"Güncelleme sunucusuna ulaşılamadı (çevrimdışı çalışma korunuyor): {exc}",
            )
            with self._lock:
                self.state["last_check"] = info.to_dict()
                self._save_state()
            return info
        except Exception as exc:
            info = AppReleaseInfo(
                current_version=self.current_version,
                checked_at=checked_at,
                error=f"Sürüm bilgisi okunamadı: {exc}",
            )
            with self._lock:
                self.state["last_check"] = info.to_dict()
                self._save_state()
            return info

        # GitHub Releases API boş veya henüz sürüm yayınlanmamış olabilir
        if not isinstance(payload, dict) or payload.get("draft") or payload.get("prerelease"):
            info = AppReleaseInfo(
                current_version=self.current_version,
                checked_at=checked_at,
                notes_tr="Henüz yeni bir kararlı sürüm yayınlanmadı.",
            )
            with self._lock:
                self.state["last_check"] = info.to_dict()
                self._save_state()
            return info

        tag = str(payload.get("tag_name") or "").strip()
        ver_str = tag.lstrip("vV")
        if not is_stable_semver(ver_str):
            info = AppReleaseInfo(
                current_version=self.current_version,
                checked_at=checked_at,
                error=f"Kararlı semantik sürüm biçimi doğrulanamadı ({tag or 'boş'}).",
            )
            with self._lock:
                self.state["last_check"] = info.to_dict()
                self._save_state()
            return info

        release_url = str(payload.get("html_url") or GITHUB_RELEASES_PAGE_URL)
        published_at = str(payload.get("published_at") or "")[:19]
        body_notes = str(payload.get("body") or "").strip()

        if not is_newer_stable(ver_str, self.current_version):
            info = AppReleaseInfo(
                current_version=self.current_version,
                available_version=ver_str,
                update_available=False,
                published_at=published_at,
                notes_tr=body_notes,
                release_url=release_url,
                checked_at=checked_at,
            )
            with self._lock:
                self.state["last_check"] = info.to_dict()
                self._save_state()
            return info

        assets = {
            str(a.get("name") or ""): str(a.get("browser_download_url") or "")
            for a in (payload.get("assets") or [])
            if isinstance(a, dict)
        }
        manifest_url = assets.get(MANIFEST_ASSET_NAME, "")
        sig_url = assets.get(MANIFEST_SIG_ASSET_NAME, "")
        if not manifest_url or not sig_url:
            info = AppReleaseInfo(
                current_version=self.current_version,
                available_version=ver_str,
                update_available=False,
                published_at=published_at,
                notes_tr=body_notes,
                release_url=release_url,
                checked_at=checked_at,
                signature_verified=False,
                mandatory_verified=False,
                error="Sürüm manifestosu veya kriptografik imza dosyası eksik; güncelleme güvenlik nedeniyle reddedildi.",
            )
            with self._lock:
                self.state["last_check"] = info.to_dict()
                self._save_state()
            return info

        try:
            manifest_bytes = self._fetch_bytes(
                manifest_url,
                limit=MAX_MANIFEST_BYTES,
                timeout=timeout,
                allow_local_test_urls=self.allow_local_test_urls,
            )
            sig_bytes = self._fetch_bytes(
                sig_url,
                limit=MAX_SIGNATURE_BYTES,
                timeout=timeout,
                allow_local_test_urls=self.allow_local_test_urls,
            )
            manifest = json.loads(manifest_bytes.decode("utf-8"))
        except (URLError, TimeoutError, OSError) as exc:
            info = AppReleaseInfo(
                current_version=self.current_version,
                offline=True,
                checked_at=checked_at,
                error=f"Sürüm manifestosu indirilemedi (çevrimdışı çalışma korunuyor): {exc}",
            )
            with self._lock:
                self.state["last_check"] = info.to_dict()
                self._save_state()
            return info
        except Exception as exc:
            info = AppReleaseInfo(
                current_version=self.current_version,
                available_version=ver_str,
                update_available=False,
                checked_at=checked_at,
                error=f"Sürüm manifestosu geçersiz: {exc}",
            )
            with self._lock:
                self.state["last_check"] = info.to_dict()
                self._save_state()
            return info

        key_id = str(manifest.get("key_id") or "").strip()
        sig_ok, sig_detail = verify_manifest_signature(
            manifest_bytes,
            sig_bytes,
            key_id=key_id,
            trusted_keys=self.trusted_public_keys,
        )
        if sig_ok and manifest_expired(manifest):
            sig_ok, sig_detail = False, "İmzalı sürüm manifestosunun geçerlilik süresi dolmuş; güncelleme reddedildi."
        if not sig_ok:
            info = AppReleaseInfo(
                current_version=self.current_version,
                available_version=ver_str,
                update_available=False,
                published_at=published_at,
                release_url=release_url,
                manifest_url=manifest_url,
                signature_url=sig_url,
                key_id=key_id,
                signature_verified=False,
                mandatory_verified=False,
                checked_at=checked_at,
                error=sig_detail,
            )
            with self._lock:
                self.state["last_check"] = info.to_dict()
                self._save_state()
            return info

        m_ver = str(manifest.get("version") or "").strip().lstrip("vV")
        if m_ver != ver_str or not is_newer_stable(m_ver, self.current_version):
            info = AppReleaseInfo(
                current_version=self.current_version,
                available_version=ver_str,
                update_available=False,
                checked_at=checked_at,
                signature_verified=False,
                mandatory_verified=False,
                error="Manifesto sürümü ile sürüm etiketi uyuşmuyor; güncelleme reddedildi.",
            )
            with self._lock:
                self.state["last_check"] = info.to_dict()
                self._save_state()
            return info

        level = str(manifest.get("update_level") or "normal").strip().lower()
        if level not in UPDATE_LEVEL_LABELS_TR:
            info = AppReleaseInfo(
                current_version=self.current_version,
                available_version=ver_str,
                update_available=False,
                checked_at=checked_at,
                signature_verified=False,
                mandatory_verified=False,
                error=f"Manifestoda tanınmayan güncelleme türü ({level}); güvenlik nedeniyle reddedildi.",
            )
            with self._lock:
                self.state["last_check"] = info.to_dict()
                self._save_state()
            return info

        archive_info = manifest.get("archive") if isinstance(manifest.get("archive"), dict) else {}
        archive_name = str(archive_info.get("filename") or "").strip()
        archive_sha256 = str(archive_info.get("sha256") or "").strip().lower()
        archive_size = int(archive_info.get("size") or 0)
        archive_url = assets.get(archive_name, "")  # Yalnız bu sürümün kendi GitHub Release varlığı kabul edilir
        sbom_info = manifest.get("sbom") if isinstance(manifest.get("sbom"), dict) else {}
        sbom_url = assets.get(str(sbom_info.get("filename") or ""), "")
        notes_tr = str(manifest.get("notes_tr") or body_notes or "").strip()

        if (
            not archive_name
            or not _ARCHIVE_NAME_RE.fullmatch(archive_name)
            or not archive_url
            or not re.fullmatch(r"[0-9a-f]{64}", archive_sha256)
        ):
            info = AppReleaseInfo(
                current_version=self.current_version,
                available_version=ver_str,
                update_available=False,
                checked_at=checked_at,
                signature_verified=False,
                mandatory_verified=False,
                error="İmzalı manifestoda geçerli paket dosyası veya SHA-256 özeti eksik.",
            )
            with self._lock:
                self.state["last_check"] = info.to_dict()
                self._save_state()
            return info

        info = AppReleaseInfo(
            current_version=self.current_version,
            available_version=m_ver,
            update_available=True,
            level=level,
            level_label_tr=UPDATE_LEVEL_LABELS_TR[level],
            published_at=str(manifest.get("published_at") or published_at)[:19],
            notes_tr=notes_tr,
            release_url=release_url,
            archive_name=archive_name,
            archive_url=archive_url,
            archive_sha256=archive_sha256,
            archive_size=archive_size,
            manifest_url=manifest_url,
            signature_url=sig_url,
            sbom_url=sbom_url,
            key_id=sig_detail,
            signature_verified=True,
            mandatory_verified=(level == "mandatory"),
            offline=False,
            checked_at=checked_at,
            error="",
        )
        with self._lock:
            self.state["last_check"] = info.to_dict()
            self._store_verified_manifest(manifest_bytes, sig_bytes, m_ver)
            self._save_state()
        return info

    def _create_app_backup(self, previous_version: str) -> Path:
        stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
        if self.backups_dir.is_dir():
            for half in self.backups_dir.iterdir():  # yarıda kalmış yedek; üstveri en son yazılır
                if half.is_dir() and not half.is_symlink() and not (half / "backup-meta.json").exists():
                    shutil.rmtree(half, ignore_errors=True)
        backup_dir = self.backups_dir / f"{stamp}-v{previous_version}"
        files_dir = backup_dir / "files"
        files_dir.mkdir(parents=True, exist_ok=True, mode=0o700)

        backed_up: list[str] = []
        absent: list[str] = []
        for entry in MANAGED_APP_ENTRIES:
            if entry in PROTECTED_USER_PATHS:
                continue
            src = self.app_root / entry
            if not src.exists():
                absent.append(entry)
                continue
            dst = files_dir / entry
            if src.is_dir():
                shutil.copytree(
                    src,
                    dst,
                    symlinks=False,
                    ignore=shutil.ignore_patterns("__pycache__", "*.pyc", ".runtime", ".dev"),
                )
            else:
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
            backed_up.append(entry)

        site = _site_packages(self.venv)
        if site.is_dir():
            _link_tree(site, self.venv / PACKAGE_BACKUPS / backup_dir.name / site.parent.name)

        meta = {
            "previous_version": previous_version,
            "venv": str(self.venv) if site.is_dir() else "",
            "created_at": utc_now_iso(),
            "app_root": str(self.app_root),
            "entries": backed_up,
            # Yedek anında olmayan yönetilen girdiler: geri dönüşte yeni sürümün eklediği
            # bu girdiler kaldırılır (kullanıcı verisi yolları hiçbir zaman bu listede olmaz).
            "absent_entries": absent,
        }
        (backup_dir / "backup-meta.json").write_text(
            json.dumps(meta, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        # Eski yedekleri makul sayıda tut (en son 3 yedek).
        all_bks = sorted(
            [p for p in self.backups_dir.iterdir() if p.is_dir() and (p / "backup-meta.json").is_file()],
            key=lambda p: p.name,
            reverse=True,
        )
        for old in all_bks[3:]:
            shutil.rmtree(old, ignore_errors=True)
        return backup_dir

    def _prune_packages(self, keep: str) -> None:
        folder = self.venv / PACKAGE_BACKUPS
        for old in folder.iterdir() if folder.is_dir() else ():
            if old.name != keep:
                shutil.rmtree(old, ignore_errors=True)

    def _restore_packages(self, backup_dir: Path, venv: Path) -> bool:
        """Paket klasörünü yedekten yeniden kurup yerine koyar. Yedek tüketilmez: hangi adımda kesilirse kesilsin yinelenir.
        Arada paket klasörü bir an yoktur; kurtarıcı yalnız standart kitaplıkla çalıştığı için bundan etkilenmez."""
        site = _site_packages(venv)
        saved = venv / PACKAGE_BACKUPS / backup_dir.name / site.parent.name
        if not saved.is_dir():
            return False  # ortam yeniden kurulmuş ya da Python sürümü değişmiş
        new, old = site.with_name(".site-packages.yaver-new"), site.with_name(".site-packages.yaver-old")
        for stale in (new, old):
            if stale.exists():
                shutil.rmtree(stale)
        _link_tree(saved, new)
        if site.exists():
            os.replace(site, old)
        os.replace(new, site)
        shutil.rmtree(old, ignore_errors=True)
        return True

    def _correct_install_records(self) -> None:
        """kur.sh yeni sürümün kaydına bakıp "paketler güncel" demesin; özet kaydı da kurulu paketleri göstersin."""
        state = Path(os.environ.get("XDG_STATE_HOME") or Path.home() / ".local" / "state") / "yaver-linux"
        (state / "install-fingerprint").unlink(missing_ok=True)
        locks = _lock_files(self.app_root)
        if locks and (state / "kilit").is_dir():
            for name, data in locks.items():
                (state / "kilit" / name).write_bytes(data)

    def _restore_from_backup(self, backup_dir: Path) -> str:
        meta_path = backup_dir / "backup-meta.json"
        if not meta_path.is_file():
            raise FileNotFoundError("Geri alma yedeği üstverisi bulunamadı.")
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        files_dir = backup_dir / "files"
        entries = list(meta.get("entries") or [])
        other_locks = _lock_files(files_dir) != _lock_files(self.app_root)
        for entry in entries:
            if entry == "yaver":
                continue
            if entry in PROTECTED_USER_PATHS or entry not in MANAGED_APP_ENTRIES:
                continue
            src = files_dir / entry
            dst = self.app_root / entry
            if not src.exists():
                continue
            if dst.is_dir() and not dst.is_symlink():
                shutil.rmtree(dst)
            elif src.is_dir() and (dst.exists() or dst.is_symlink()):
                dst.unlink()  # tek dosya aşağıda yerinde değişir: başlatıcı hiçbir an eksik kalmaz
            if src.is_dir():
                shutil.copytree(src, dst, symlinks=False)
            else:
                tmp_file = dst.with_name(f".{dst.name}.yaver-new")
                shutil.copy2(src, tmp_file)
                os.replace(tmp_file, dst)
        for entry in list(meta.get("absent_entries") or []):
            if entry in PROTECTED_USER_PATHS or entry not in MANAGED_APP_ENTRIES or entry in entries:
                continue
            dst = self.app_root / entry
            if dst.is_symlink() or dst.is_file():
                dst.unlink()
            elif dst.is_dir():
                shutil.rmtree(dst)
        for entry in MANAGED_APP_ENTRIES:
            for stale in (self.app_root / f".{entry}.yaver-new", self.app_root / f".{entry}.yaver-old"):
                if stale.is_dir() and not stale.is_symlink():
                    shutil.rmtree(stale, ignore_errors=True)
                elif stale.exists() or stale.is_symlink():
                    stale.unlink()
        venv = str(meta.get("venv") or "")
        returned = bool(venv) and self._restore_packages(backup_dir, Path(venv))
        self._package_note = "" if returned or not (venv or other_locks) else PACKAGES_LEFT_TR.format(self.app_root)
        if returned or other_locks:
            self._correct_install_records()
        # Eski sürümün başlatıcısı işareti tanımaz: önce işaret kalkar, başlatıcı en son değişir.
        self._clear_pending()
        if "yaver" in entries and (files_dir / "yaver").is_file():
            tmp_file = self.app_root / ".yaver.yaver-new"
            shutil.copy2(files_dir / "yaver", tmp_file)
            os.replace(tmp_file, self.app_root / "yaver")
        restored_ver = _read_version_from_source_tree(self.app_root) or str(meta.get("previous_version") or "")
        self.current_version = restored_ver
        return restored_ver

    def _apply_extracted_tree(self, staged_root: Path) -> None:
        for entry in MANAGED_APP_ENTRIES:
            if entry in PROTECTED_USER_PATHS:
                continue
            src = staged_root / entry
            if not src.exists():
                continue
            dst = self.app_root / entry
            if src.is_dir():
                tmp_new = self.app_root / f".{entry}.yaver-new"
                tmp_old = self.app_root / f".{entry}.yaver-old"
                for stale in (tmp_new, tmp_old):
                    if stale.is_dir():
                        shutil.rmtree(stale)
                    elif stale.exists() or stale.is_symlink():
                        stale.unlink()
                shutil.copytree(src, tmp_new, symlinks=False)
                if dst.exists() or dst.is_symlink():
                    os.replace(dst, tmp_old)
                try:
                    os.replace(tmp_new, dst)
                except Exception:
                    if tmp_old.exists() and not dst.exists():
                        os.replace(tmp_old, dst)
                    raise
                if tmp_old.is_dir():
                    shutil.rmtree(tmp_old, ignore_errors=True)
            else:
                tmp_file = dst.with_name(f".{dst.name}.yaver-new")
                shutil.copy2(src, tmp_file)
                os.replace(tmp_file, dst)

    def install_update(
        self,
        release_info: AppReleaseInfo | None = None,
        *,
        progress_cb: Callable[[float, str], None] | None = None,
        cancel_event: threading.Event | None = None,
        active_task_check: Callable[[], bool] | None = None,
    ) -> AppUpdateResult:
        """Doğrulanmış sürümü tek tıkla indirir, doğrular, yedekler, kurar; hatada otomatik geri alır."""
        def _prog(pct: float, msg: str) -> None:
            if callable(progress_cb):
                try:
                    progress_cb(max(0.0, min(1.0, float(pct))), msg)
                except Exception:
                    pass

        if callable(active_task_check) and active_task_check():
            return AppUpdateResult(
                ok=False,
                previous_version=self.current_version,
                error="Aktif görev çalışırken güncelleme başlatılmaz. Görev tamamlandıktan sonra yeniden deneyin.",
            )

        info = release_info or self.last_release_info
        if not info.update_available or not info.signature_verified:
            return AppUpdateResult(
                ok=False,
                previous_version=self.current_version,
                error="İmzası doğrulanmış geçerli bir güncelleme bulunamadı; kurulum güvenlik nedeniyle engellendi.",
            )

        if not is_newer_stable(str(info.available_version or ""), self.current_version):
            # The answer may be from an earlier check; a signature says who made a version, not that it is newer.
            return AppUpdateResult(ok=False, previous_version=self.current_version,
                                   error="Bulunan sürüm kurulu olandan yeni değil; güncellemeleri yeniden denetle.")

        supported, guidance = self.self_update_support()
        if not supported:
            return AppUpdateResult(
                ok=False,
                previous_version=self.current_version,
                message_tr=guidance,
                error=guidance,
            )

        if not _ARCHIVE_NAME_RE.fullmatch(str(info.archive_name or "")):
            return AppUpdateResult(
                ok=False,
                previous_version=self.current_version,
                error="Güncelleme paketi adı güvenli değil; kurulum reddedildi.",
            )

        try:
            with self._lock, self._exclusive() as lock_fd:
                return self._install_locked(info, _prog, cancel_event, lock_fd)
        except (UpdateInProgress, OSError) as exc:
            return AppUpdateResult(ok=False, previous_version=self.current_version, error=str(exc))

    def _install_locked(self, info: AppReleaseInfo, _prog: Callable[[float, str], None],
                        cancel_event: threading.Event | None, lock_fd: int) -> AppUpdateResult:
        if not is_newer_stable(str(info.available_version or ""), self.current_version):
            return AppUpdateResult(ok=False, previous_version=self.current_version,
                                   error="Bulunan sürüm kurulu olandan yeni değil; güncellemeleri yeniden denetle.")
        on_disk = _read_version_from_source_tree(self.app_root)
        if on_disk and not is_newer_stable(info.available_version, on_disk):
            return AppUpdateResult(ok=False, previous_version=self.current_version,
                                   error=f"Diskteki sürüm ({on_disk}) zaten daha yeni ya da aynı. Yaver'i yeniden başlatın.")
        if (self.app_root / PENDING_MARKER).exists():
            return AppUpdateResult(ok=False, previous_version=self.current_version,
                                   error="Önceki güncelleme yarım kaldı. Yaver'i yeniden başlatın; önceki sürüm geri yüklenecek.")
        prev_ver = on_disk or self.current_version
        backup_dir: Path | None = None
        swapped = False
        try:
            with tempfile.TemporaryDirectory(prefix="yaver-update-stage-") as td:
                os.chmod(td, 0o700)
                stage = Path(td)
                archive_path = stage / info.archive_name
                partial_path = stage / f"{info.archive_name}.part"

                _prog(0.03, "İmzalı sürüm manifestosu yeniden doğrulanıyor…")
                self._reverify_release_info(info)

                _prog(0.05, f"Sürüm {info.available_version} indiriliyor…")

                def _dl_prog(done: int, total: int) -> None:
                    ratio = (done / total) if total > 0 else 0.5
                    _prog(0.05 + 0.35 * min(1.0, ratio), f"İndiriliyor ({done // 1024} KiB)…")

                # Yarım indirme hiçbir zaman uygulanmaz: önce geçici .part dosyasına iner,
                # boyut + SHA-256 doğrulanmadan kurulum adımına geçilmez.
                self._download_file(
                    info.archive_url,
                    partial_path,
                    max_bytes=MAX_ARCHIVE_BYTES,
                    allow_local_test_urls=self.allow_local_test_urls,
                    progress_cb=_dl_prog,
                    cancel_event=cancel_event,
                )

                if cancel_event is not None and cancel_event.is_set():
                    raise InterruptedError("Güncelleme indirme sonrasında iptal edildi.")

                got_size = partial_path.stat().st_size if partial_path.is_file() else -1
                if got_size <= 0 or (info.archive_size and got_size != int(info.archive_size)):
                    raise ValueError(
                        f"Güncelleme paketi eksik veya yarım indirildi ({max(got_size, 0)}/"
                        f"{info.archive_size or '?'} bayt); mevcut sürüm değiştirilmedi."
                    )
                os.replace(partial_path, archive_path)

                _prog(0.45, "SHA-256 bütünlük ve imza doğrulanıyor…")
                actual_sha = sha256_file(archive_path)
                if actual_sha.lower() != info.archive_sha256.lower():
                    raise ValueError(
                        f"Paket SHA-256 doğrulaması başarısız (beklenen: {info.archive_sha256[:12]}…, "
                        f"ölçülen: {actual_sha[:12]}…)."
                    )

                _prog(0.55, "Paket güvenli biçimde açılıyor ve doğrulanıyor…")
                extract_dir = stage / "extracted"
                extract_dir.mkdir(mode=0o700)
                staged_root = _safe_extract_tarball(archive_path, extract_dir)
                extracted_ver = _read_version_from_source_tree(staged_root)
                if extracted_ver != info.available_version:
                    raise ValueError(
                        f"Arşiv içindeki sürüm ({extracted_ver or 'yok'}) imzalı manifesto sürümüyle "
                        f"({info.available_version}) uyuşmuyor."
                    )

                if cancel_event is not None and cancel_event.is_set():
                    raise InterruptedError("Güncelleme kurulum öncesi iptal edildi.")

                _prog(0.65, "Mevcut sürüm yedekleniyor (kullanıcı verileri korunuyor)…")
                backup_dir = self._create_app_backup(prev_ver)
                self.state["last_backup"] = {
                    "previous_version": prev_ver,
                    "target_version": info.available_version,
                    "backup_dir": str(backup_dir),
                    "created_at": utc_now_iso(),
                }
                self._save_state()
                self._prune_packages(backup_dir.name)

                _prog(0.75, f"Yaver Linux {info.available_version} kuruluyor…")
                # Yedek hazır: kısmi uygulama hatasında da geri dönüş yapılabilmesi için
                # bayrak dosya yazımından ÖNCE, kesintiye karşı işaret yazıldıktan SONRA kalkar.
                self._mark_pending(backup_dir, info.available_version)
                swapped = True
                self._apply_extracted_tree(staged_root)

                if cancel_event is not None and cancel_event.is_set():
                    raise InterruptedError("Güncelleme kurulum sırasında yarıda kesildi; otomatik geri dönülüyor.")

                if self.run_kur_sh and (self.app_root / "kur.sh").is_file():
                    _prog(0.84, "kur.sh güncelleme ve bağımlılık doğrulaması çalışıyor…")
                    env = dict(os.environ)
                    env.setdefault("YAVER_SKIP_PIP", "0")
                    self._run_kur_sh(env, lock_fd)

                _prog(0.92, "Kurulum sonrası bütünlük ve açılış doğrulaması yapılıyor…")
                if callable(self._post_install_hook):
                    self._post_install_hook(self.app_root, info.available_version)
                else:
                    self._verify_installed_import(info.available_version)

                self.current_version = info.available_version
                self.state["last_check"] = AppReleaseInfo(
                    current_version=info.available_version,
                    available_version=info.available_version,
                    update_available=False,
                    checked_at=utc_now_iso(),
                ).to_dict()
                self._append_history({
                    "action": "update",
                    "ok": True,
                    "from_version": prev_ver,
                    "to_version": info.available_version,
                    "level": info.level,
                    "backup_dir": str(backup_dir),
                })
                self._clear_pending()  # en son: buraya kadar ölen kurulum bir sonraki açılışta geri alınır
                _prog(1.0, f"Yaver Linux {info.available_version} kuruldu. Uygulama yeniden başlatılmaya hazır.")
                return AppUpdateResult(
                    ok=True,
                    rolled_back=False,
                    previous_version=prev_ver,
                    new_version=info.available_version,
                    backup_dir=str(backup_dir),
                    restart_required=True,
                    message_tr=(
                        f"Yaver Linux {prev_ver} → {info.available_version} sürümüne güvenle güncellendi. "
                        "Hesaplarınız, hafızanız ve ayarlarınız korundu. Değişikliklerin etkinleşmesi için "
                        "yalnızca Yaver uygulaması yeniden başlatılacak (bilgisayar yeniden başlatılmaz)."
                    ),
                )
        except Exception as exc:
            rolled_back = False
            rb_note = ""
            if swapped and backup_dir is not None and backup_dir.is_dir():
                _prog(0.95, "Güncelleme başarısız oldu; önceki sürüme otomatik güvenli geri dönüş yapılıyor…")
                try:
                    restored = self._restore_from_backup(backup_dir)
                    rolled_back = True
                    rb_note = f" Önceki sürüm ({restored}) otomatik geri yüklendi; kullanıcı verileri korundu.{self._package_note}"
                except Exception as rb_exc:
                    rb_note = f" Otomatik geri alma sırasında ek hata: {rb_exc}"
            self._append_history({
                "action": "update_failed",
                "ok": False,
                "rolled_back": rolled_back,
                "from_version": prev_ver,
                "to_version": info.available_version,
                "error": str(exc)[:240],
            })
            return AppUpdateResult(
                ok=False,
                rolled_back=rolled_back,
                previous_version=prev_ver,
                new_version=prev_ver,
                backup_dir=str(backup_dir or ""),
                restart_required=False,
                message_tr=f"Güncelleme tamamlanamadı.{rb_note}",
                error=f"{exc}{rb_note}",
            )

    def _run_kur_sh(self, env: dict[str, str], lock_fd: int, timeout: float = 900) -> None:
        # Kilit kur.sh'ye de geçer: Yaver ölse bile kur.sh bitmeden kurtarma başlamaz.
        proc = subprocess.Popen(
            ["bash", str(self.app_root / "kur.sh"), "--guncelle", "--no-models", "--no-desktop", "--no-services",
             *([] if self.venv == self.app_root / ".venv" else ["--venv", str(self.venv)])],
            cwd=str(self.app_root), env=env, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            text=True, pass_fds=(lock_fd,), start_new_session=True,
        )
        try:
            _, err = proc.communicate(timeout=timeout)
        except BaseException:
            # Geri yükleme başlamadan kur.sh'nin alt süreçleri de durmuş olmalı.
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.communicate()
            raise
        if proc.returncode != 0:
            raise RuntimeError(f"kur.sh güncelleme adımı başarısız oldu: {err.strip()[:260]}")

    def _verify_installed_import(self, expected_version: str) -> None:
        env = dict(os.environ)
        env["PYTHONPATH"] = str(self.app_root / "src")
        res = subprocess.run(
            [
                sys.executable,
                "-c",
                f"import yaver_linux; assert yaver_linux.__version__ == {expected_version!r}, yaver_linux.__version__",
            ],
            cwd=str(self.app_root),
            env=env,
            capture_output=True,
            text=True,
            timeout=20,
            check=False,
        )
        if res.returncode != 0:
            raise RuntimeError(f"Kurulum sonrası sürüm doğrulaması başarısız: {res.stderr.strip()[:220]}")

    def rollback_last_update(self) -> AppUpdateResult:
        """Son uygulama güncelleme yedeğine güvenli geri dönüş yapar (çevrimdışında da çalışır)."""
        try:
            with self._lock, self._exclusive():
                return self._rollback_locked()
        except (UpdateInProgress, OSError) as exc:
            return AppUpdateResult(ok=False, previous_version=self.current_version, error=str(exc))

    def _rollback_locked(self) -> AppUpdateResult:
        marker = self.app_root / PENDING_MARKER
        half_done = marker.is_file()
        if half_done:
            # Ağaç zaten yarım: geçerli işaret ve kurtarıcı yeniden yazılmaz, işaretin gösterdiği yedeğe dönülür.
            bdir = Path((marker.read_text(encoding="utf-8").splitlines() or [""])[0])
        else:
            bdir = Path(str((self.state.get("last_backup") or {}).get("backup_dir") or ""))
        if not bdir.is_dir() or not (bdir / "backup-meta.json").is_file():
            return AppUpdateResult(
                ok=False,
                previous_version=self.current_version,
                error="Geri alınacak uygulama güncelleme yedeği bulunamadı.",
            )
        prev_before_rb = _read_version_from_source_tree(self.app_root) or self.current_version
        try:
            if not half_done:
                self._mark_pending(bdir, _read_version_from_source_tree(bdir / "files"))
            restored = self._restore_from_backup(bdir)
            self._append_history({
                "action": "rollback",
                "ok": True,
                "from_version": prev_before_rb,
                "to_version": restored,
                "backup_dir": str(bdir),
            })
            return AppUpdateResult(
                ok=True,
                rolled_back=True,
                previous_version=prev_before_rb,
                new_version=restored,
                backup_dir=str(bdir),
                restart_required=True,
                message_tr=(
                    f"Yaver Linux {restored} sürümüne güvenle geri döndürüldü. "
                    f"Hesaplarınız, hafızanız, öğrenme verileriniz ve ayarlarınız korundu.{self._package_note}"
                ),
            )
        except Exception as exc:
            self._append_history({"action": "rollback_failed", "ok": False, "from_version": prev_before_rb,
                                  "error": str(exc)[:240]})
            return AppUpdateResult(
                ok=False,
                rolled_back=False,
                previous_version=prev_before_rb,
                error=f"Geri alma tamamlanamadı: {exc}",
            )


def spawn_application_restart(app_root: Path, *, profile: Path | None = None, delay_seconds: float = 0.8) -> None:
    """Bilgisayarı yeniden başlatmadan YALNIZCA Yaver Linux uygulamasını temiz yeniden başlatır."""
    launcher = app_root / "yaver"
    args = [str(launcher)] if launcher.is_file() and os.access(launcher, os.X_OK) else [sys.executable, "-m", "yaver_linux"]
    if profile is not None:
        args += ["--profile", str(profile)]
    helper_code = (
        "import subprocess, time, sys\n"
        f"time.sleep({max(0.2, float(delay_seconds)):.2f})\n"
        "subprocess.Popen(sys.argv[1:], start_new_session=True)\n"
    )
    subprocess.Popen(
        [sys.executable, "-c", helper_code, *args],
        cwd=str(app_root),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
        close_fds=True,
    )


def main(argv: list[str]) -> int:
    """`yaver` başlatıcısı, yarım kalan güncellemeyi yedekteki sağlam kodla buradan geri alır."""
    if len(argv) != 2 or argv[0] != "--recover":
        return 2
    root = Path(argv[1]).resolve()
    try:
        backup_dir = Path((root / PENDING_MARKER).read_text(encoding="utf-8").splitlines()[0])
        manager = AppUpdateManager(app_root=root, state_dir=backup_dir.parent.parent)
        restored = manager.recover_interrupted_update()
    except FileNotFoundError as exc:
        if not (root / PENDING_MARKER).exists():
            return 0
        print(f"Yarım kalan güncelleme geri alınamadı: {exc}", file=sys.stderr)
        return 1
    except UpdateInProgress as exc:
        print(exc, file=sys.stderr)
        return 3
    except Exception as exc:
        print(f"Yarım kalan güncelleme geri alınamadı: {exc}", file=sys.stderr)
        return 1
    if restored:
        print(f"Yarım kalan güncelleme geri alındı; Yaver Linux {restored} açılıyor.{manager._package_note}", file=sys.stderr)
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
