"""Root-owned setup helper, invoked ONLY through pkexec as /usr/lib/yaver-linux/setup-helper.

Closed operation set, no shell, no caller-supplied code:
- `helpers-update`   installs `yaver-linux-helpers` from the signed `yaver-local` repo (SigLevel = Required).
- `helpers-import`   copies signed repo files from the caller's stage dir after `pacman-key --verify`, only when the owner of
                     the key that signed the published repo signed them too, then updates.
- `access-install`   writes the caller's own watch list and enables the packaged access monitor.
- `access-uninstall` stops the monitor and removes its configuration.
"""
from __future__ import annotations

import importlib
import importlib.util
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tarfile
import tempfile

try:
    access = importlib.import_module(".install_guardian_access_monitor", __package__)
except ImportError:
    from ..paths import project_root
    _access_spec = importlib.util.spec_from_file_location(
        "install_guardian_access_monitor",
        project_root() / "tools" / "install_guardian_access_monitor.py",
    )
    if _access_spec is None or _access_spec.loader is None:
        raise
    access = importlib.util.module_from_spec(_access_spec)
    _access_spec.loader.exec_module(access)
from .native_alpm import YAVER_HELPER_PACKAGE, YAVER_HELPER_REPO, YAVER_HELPER_REPO_DIR, check_helper_repository, trusted_system_path

HELPER_DIR = Path("/usr/lib/yaver-linux")
OPERATIONS = ("helpers-update", "helpers-import", "access-install", "access-uninstall")
_REPO_FILE_RE = re.compile(
    rf"(?:{YAVER_HELPER_PACKAGE}-[A-Za-z0-9][A-Za-z0-9._+:-]*\.pkg\.tar\.(?:zst|xz|gz)|{YAVER_HELPER_REPO}\.(?:db|files)\.tar\.gz)(?:\.sig)?")
_MAX_FILE, _MAX_FILES = 64 * 1024 * 1024, 16  # one package, two lists, their signatures, and room for a rebuild


class SetupError(RuntimeError):
    pass


def _run(argv: list[str], *, timeout: int = 280) -> subprocess.CompletedProcess:
    return subprocess.run(argv, capture_output=True, text=True, timeout=timeout, check=False)


def _snapshot(*args: str) -> str:
    if not Path("/usr/bin/snapper").is_file() or not Path("/etc/snapper/configs/root").is_file():
        return ""
    r = _run(["/usr/bin/snapper", "-c", "root", "create", *args, "--print-number"], timeout=60)
    return r.stdout.strip() if r.returncode == 0 and r.stdout.strip().isdigit() else ""


def only_yaver_repo(*, run=_run) -> str:
    """A pacman.conf that knows nothing but Yaver's own signed repository. The database, its lock, the keyring and the hooks stay the
    system's, so only Yaver's list is refreshed: the distribution's lists stay as old as the installed packages, and a dependency
    that is not met stops the work instead of being taken from a newer list (no partial upgrade)."""
    lines = ["[options]"]
    for key in ("RootDir", "DBPath", "CacheDir", "HookDir", "GPGDir", "LogFile", "Architecture"):
        r = run(["/usr/bin/pacman-conf", key], timeout=20)
        if r.returncode != 0:
            raise SetupError("pacman ayarları okunamadı; hiçbir şey değiştirilmedi.")
        for value in r.stdout.split():
            if not re.fullmatch(r"[A-Za-z0-9/._+-]+", value):
                raise SetupError(f"pacman ayarı beklenmeyen biçimde: {key}")
            lines.append(f"{key} = {value}")
    return "\n".join([*lines, "SigLevel = Required TrustedOnly", f"[{YAVER_HELPER_REPO}]", "SigLevel = Required TrustedOnly",
                      f"Server = {YAVER_HELPER_REPO_DIR.as_uri()}", ""])


def refuse_older(package: str, *, run=_run, options: tuple[str, ...] = ()) -> None:
    """An old package keeps its good signature: a version with a known hole must not come back with it."""
    installed = run(["/usr/bin/pacman", "-Q", YAVER_HELPER_PACKAGE], timeout=20)
    if installed.returncode != 0:
        return  # the first one
    if package.startswith("/"):
        offered = run(["/usr/bin/pacman", "-Qp", package], timeout=60)
        new = (offered.stdout.split() or [""])[-1]
    else:
        offered = run(["/usr/bin/pacman", "-Sp", *options, "--print-format", "%v", package], timeout=60)
        new = offered.stdout.strip()
    old = (installed.stdout.split() or [""])[-1]
    order = run(["/usr/bin/vercmp", new, old], timeout=20).stdout.strip() if offered.returncode == 0 and new and old else ""
    if order not in ("0", "1"):
        raise SetupError(f"Depodaki yardımcı sürümü ({new or 'okunamadı'}) kurulu olandan ({old or 'okunamadı'}) yeni değil; kurulmadı.")


def check_list(database: Path, packages: list[Path], *, run=_run) -> None:
    """The store's list and the packages beside it belong together. An old signed list would offer the old package again."""
    versions = set()
    for package in packages:
        named = (run(["/usr/bin/pacman", "-Qp", str(package)], timeout=60).stdout.split() or [""])
        if len(named) != 2 or named[0] != YAVER_HELPER_PACKAGE:
            raise SetupError(f"Paket {YAVER_HELPER_PACKAGE} değil ({named[0][:60] or 'okunamadı'}); hiçbir dosya değiştirilmedi.")
        versions.add(named[1])
    listed: set[str] = set()
    try:
        with tarfile.open(database, "r:gz") as tar:
            for entry in tar:
                listed.add(entry.name.strip("/").split("/")[0])
                if len(listed) > 8:
                    break
    except (OSError, EOFError, tarfile.TarError):
        listed = set()
    # None of the packages is older than the installed one (refuse_older), so neither is the one listed.
    if len(listed) != 1 or not listed <= {f"{YAVER_HELPER_PACKAGE}-{version}" for version in versions}:
        raise SetupError("Deponun listesi yanındaki paketi göstermiyor; hiçbir dosya değiştirilmedi.")


def update_helpers(*, run=_run) -> str:
    check_helper_repository()
    with tempfile.TemporaryDirectory(prefix="yaver-pacman-") as private:  # root's own, mode 0700
        conf = Path(private) / "pacman.conf"
        conf.write_text(only_yaver_repo(run=run), encoding="utf-8")
        return _update_helpers(("--config", str(conf)), run=run)


def _update_helpers(only_yaver: tuple[str, ...], *, run) -> str:
    package = f"{YAVER_HELPER_REPO}/{YAVER_HELPER_PACKAGE}"
    r = run(["/usr/bin/pacman", "-Sy", *only_yaver, "--noconfirm"])
    if r.returncode != 0:
        raise SetupError(((r.stderr.strip() or r.stdout.strip()).splitlines() or ["pacman başarısız"])[-1][:200])
    refuse_older(package, run=run, options=only_yaver)
    pre = _snapshot("-t", "pre", "-d", "yaver-linux-helpers guncelleme")
    # Older installs hold an unowned copy of the monitor; only that one path may be taken over by the package.
    r = run(["/usr/bin/pacman", "-S", *only_yaver, "--needed", "--noconfirm",
             "--overwrite", "usr/lib/yaver-linux/guardian-access-monitor", package])
    if pre:
        _snapshot("-t", "post", "--pre-number", pre, "-d", "yaver-linux-helpers guncellendi")
    if r.returncode != 0:
        raise SetupError(((r.stderr.strip() or r.stdout.strip()).splitlines() or ["pacman başarısız"])[-1][:200])
    for name in ("management-helper", "admin-helper"):
        if run([str(HELPER_DIR / name), "--check"], timeout=20).returncode != 0:
            raise SetupError(f"Kurulan {name} doğrulanamadı.")
    run(["/usr/bin/systemctl", "daemon-reload"], timeout=30)
    run(["/usr/bin/systemctl", "try-restart", access.UNIT.name], timeout=30)
    return "Yetkili yardımcılar imzalı depodan güncellendi."


def collect_stage(stage: str, uid: int, target: Path) -> list[str]:
    """Copy only expected repo files owned by the caller; links and special files are refused."""
    names: list[str] = []
    dir_fd = os.open(stage, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        if os.fstat(dir_fd).st_uid != uid:
            raise SetupError("Hazırlık dizini onayı veren kullanıcıya ait değil.")
        expected = sorted(n for n in os.listdir(dir_fd) if _REPO_FILE_RE.fullmatch(n))
        if len(expected) > _MAX_FILES:
            raise SetupError("Hazırlık dizininde çok fazla dosya var; hiçbiri alınmadı.")
        for name in expected:
            fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=dir_fd)
            with os.fdopen(fd, "rb") as src:
                info = os.fstat(fd)
                if not stat.S_ISREG(info.st_mode) or info.st_uid != uid or info.st_nlink != 1 or info.st_size > _MAX_FILE:
                    raise SetupError(f"Beklenmeyen dosya reddedildi: {name}")
                data = src.read(_MAX_FILE + 1)
            if len(data) > _MAX_FILE:
                raise SetupError(f"Beklenmeyen dosya reddedildi: {name}")
            (target / name).write_bytes(data)
            names.append(name)
    finally:
        os.close(dir_fd)
    return names


def signed_by(signature: Path, file: Path, *, run=_run) -> str:
    """Primary key fingerprint of the one good signature in pacman's keyring; "" when there is none, or more than one."""
    r = run(["/usr/bin/gpg", "--homedir", "/etc/pacman.d/gnupg", "--no-permission-warning", "--batch", "--no-tty",
             "--status-fd", "1", "--verify", str(signature), str(file)], timeout=60)
    keys = [line.split()[-1] for line in r.stdout.splitlines() if line.startswith("[GNUPG:] VALIDSIG ")]
    return keys[0] if r.returncode == 0 and len(keys) == 1 and re.fullmatch(r"[0-9A-F]{40}", keys[0]) else ""


def import_helpers(stage: str, uid: int, *, run=_run, repo_dir: Path = YAVER_HELPER_REPO_DIR) -> None:
    """Signatures are checked on root's private copies against pacman's own keyring before anything is published."""
    check_helper_repository()
    # pacman's keyring also trusts every distribution packager. Only the key already in use here may replace these files.
    published = repo_dir / f"{YAVER_HELPER_REPO}.db.tar.gz"
    owner = signed_by(repo_dir / f"{published.name}.sig", published, run=run)
    if not owner:
        raise SetupError("Yayındaki yardımcı deposunun imza sahibi okunamadı; hiçbir dosya değiştirilmedi.")
    with tempfile.TemporaryDirectory(prefix=".import-", dir=repo_dir) as tmp:
        staged = Path(tmp)
        names = collect_stage(stage, uid, staged)
        payload = [n for n in names if not n.endswith(".sig")]
        if f"{YAVER_HELPER_REPO}.db.tar.gz" not in payload or not any(".pkg.tar." in n for n in payload):
            raise SetupError("Hazırlık dizininde imzalı paket veya depo veritabanı yok.")
        for name in payload:
            if f"{name}.sig" not in names or run(
                    ["/usr/bin/pacman-key", "--verify", str(staged / f"{name}.sig"), str(staged / name)], timeout=60).returncode != 0:
                raise SetupError(f"İmza doğrulanamadı: {name}")
            if signed_by(staged / f"{name}.sig", staged / name, run=run) != owner:
                raise SetupError(f"{name} yayındaki depoyu imzalayan anahtarla imzalanmamış; hiçbir dosya değiştirilmedi. "
                                 "Anahtarı bilerek değiştirdiyseniz: docs/YETKILI_YARDIMCILAR.md")
        for name in payload:
            if ".pkg.tar." in name:
                refuse_older(str(staged / name), run=run)  # before it is published: a later "pacman -S" would take it
        for kind in ("db", "files"):
            if (listing := f"{YAVER_HELPER_REPO}.{kind}.tar.gz") in payload:
                check_list(staged / listing, [staged / n for n in payload if ".pkg.tar." in n], run=run)
        for name in names:
            if name.endswith(".sig") and name[:-4] not in payload:
                continue
            os.chmod(staged / name, 0o644)
            os.replace(staged / name, repo_dir / name)
        for kind in ("db", "files"):
            for suffix in ("", ".sig"):
                source = f"{YAVER_HELPER_REPO}.{kind}.tar.gz{suffix}"
                if (repo_dir / source).is_file():
                    link = staged / f"{kind}{suffix}"
                    link.symlink_to(source)
                    os.replace(link, repo_dir / f"{YAVER_HELPER_REPO}.{kind}{suffix}")


def read_request(stream, *, limit: int = 1_000_000) -> dict:
    raw = stream.read(limit + 1)
    if not raw or len(raw) > limit:
        raise SetupError("İstek okunamadı.")
    doc = json.loads(raw)
    if not isinstance(doc, dict):
        raise SetupError("İstek biçimi geçersiz.")
    return doc


def main() -> int:
    os.umask(0o022)
    if sys.argv[1:] == ["--check"]:
        print("Yaver setup helper protocol 1")
        return 0
    if len(sys.argv) != 2 or sys.argv[1] not in OPERATIONS or os.geteuid() != 0:
        return 1
    caller = os.environ.get("PKEXEC_UID", "")
    if not caller.isdigit() or int(caller) < 1000:
        return 1
    uid, operation = int(caller), sys.argv[1]
    os.environ.clear()
    os.environ.update(PATH="/usr/bin:/bin", LC_ALL="C.UTF-8", HOME="/root")
    os.chdir("/")
    try:
        trusted_system_path(str(Path(sys.argv[0]).resolve()))
        if operation == "helpers-import":
            import_helpers(str(read_request(sys.stdin.buffer).get("stage") or ""), uid)
            print(update_helpers())
        elif operation == "helpers-update":
            print(update_helpers())
        elif operation == "access-install":
            trusted_system_path(str(access.MONITOR))
            print(access.install(read_request(sys.stdin.buffer), uid))
        else:
            print(access.uninstall())
    except (Exception, SystemExit) as exc:
        print(str(exc)[:300] or type(exc).__name__, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
