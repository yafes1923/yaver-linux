"""Build an upstream GitHub project from source into the user's space when it ships no ready Linux binary.

General, project-agnostic rules (2026-12-13):
- The source is the GitHub-generated archive of a published release tag (or the newest tag when the project
  publishes no releases). GitHub publishes no digest for these archives, so the SHA-256 is computed, recorded in
  the install manifest and reported; nothing else is downloaded except what the project's own lock files name.
- The build system is detected from the tree (Cargo, Go modules, Meson, CMake, Autotools, plain Make). Missing
  toolchains are reported with their Arch package names; they are never installed silently.
- Dependency download (``cargo fetch`` / ``go mod download``) is the only networked step and runs no project code.
  Configure, compile and install run in Bubblewrap with the network unshared; only the extracted source tree and the
  final install folder are writable. CPU priority is lowered and every step has a time limit.
- The result lives in ``~/.local/opt/yaver-releases/<owner>-<repo>/<tag>`` with a ``.yaver-release.json`` manifest
  (method ``source``), so launch, update, verification and removal use the same paths as release installs.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import subprocess
import tarfile
import tempfile
import time
from pathlib import Path
from typing import Any, Callable

from . import external_sources as ext

MAX_SOURCE_BYTES = 256 * 1024 * 1024
STEP_TIMEOUT_S = 900.0
TOTAL_TIMEOUT_S = 1500.0

# build system -> (marker files, required tools)
_SYSTEMS: tuple[tuple[str, tuple[str, ...], tuple[str, ...]], ...] = (
    ("cargo", ("Cargo.toml",), ("cargo", "cc")),
    ("go", ("go.mod",), ("go",)),
    ("meson", ("meson.build",), ("meson", "ninja", "cc")),
    ("cmake", ("CMakeLists.txt",), ("cmake", "cc", "make")),
    ("autotools", ("configure",), ("make", "cc")),
    ("autoreconf", ("configure.ac", "configure.in"), ("autoreconf", "make", "cc")),
    ("make", ("Makefile", "makefile", "GNUmakefile"), ("make", "cc")),
)
_ARCH_PACKAGES = {"cargo": "rust", "go": "go", "meson": "meson", "ninja": "ninja", "cmake": "cmake",
                  "make": "make", "cc": "gcc", "autoreconf": "autoconf automake", "pkg-config": "pkgconf"}


class SourceBuildError(ext.ExternalSourceError):
    pass


def latest_source_ref(repo: str, *, read: ext.Reader = ext._fetch) -> dict[str, str]:
    """The newest published release tag, or the newest tag when the project publishes no releases."""
    try:
        rel = ext._json(f"{ext.GITHUB_API}/repos/{repo}/releases/latest", read)
        if isinstance(rel, dict) and rel.get("tag_name") and not rel.get("draft"):
            return {"tag": str(rel["tag_name"]), "kind": "release",
                    "page": str(rel.get("html_url") or f"https://github.com/{repo}/releases"),
                    "published_at": str(rel.get("published_at") or "")[:10]}
    except Exception:
        pass
    tags = ext._json(f"{ext.GITHUB_API}/repos/{repo}/tags?per_page=1", read)
    if isinstance(tags, list) and tags and isinstance(tags[0], dict) and tags[0].get("name"):
        return {"tag": str(tags[0]["name"]), "kind": "tag", "page": f"https://github.com/{repo}/tags",
                "published_at": ""}
    raise SourceBuildError("Projenin yayımlanmış bir sürümü veya etiketi bulunamadı; derlenecek kararlı kaynak yok.")


def extract_source(archive: Path, dest: Path) -> int:
    """Extract a source archive with the stdlib 'data' filter: in-tree relative links are kept (source trees use
    them), absolute or escaping links, device files and special permissions are refused."""
    total = 0
    with tarfile.open(archive, "r:gz") as tf:
        members = tf.getmembers()
        for m in members:
            total += max(0, m.size)
            if total > ext.MAX_EXTRACT_BYTES:
                raise SourceBuildError("Kaynak arşivi açıldığında boyut sınırını aşıyor.")
        try:
            tf.extractall(dest, members=members, filter="data")
        except tarfile.FilterError as exc:
            raise SourceBuildError(f"Kaynak arşivinde güvenli olmayan öge var: {exc}") from exc
    return total


def detect_build_system(src: Path) -> tuple[str, tuple[str, ...]]:
    for name, markers, tools in _SYSTEMS:
        if any((src / m).is_file() for m in markers):
            return name, tools
    raise SourceBuildError("Kaynak ağacında tanınan bir derleme sistemi yok (Cargo, Go, Meson, CMake, Autotools, Make).")


def missing_tools(tools: tuple[str, ...], which: Callable[[str], str | None] = shutil.which) -> list[str]:
    return [t for t in tools if not which(t)]


# Optional build features the project itself documents (e.g. "To use the output feature, compile with
# --enable-cairo"). Only feature switches are accepted: no paths, prefixes, compiler or shell text.
_CONFIGURE_FEATURE_RE = re.compile(r"--(?:enable|disable|with|without)-[a-z0-9][a-z0-9_-]{0,47}(?:=[A-Za-z0-9._-]{1,32})?")
_DEFINE_FEATURE_RE = re.compile(r"-D[A-Za-z][A-Za-z0-9_]{0,63}=[A-Za-z0-9._-]{1,32}")
_FORBIDDEN_DEFINES = ("CMAKE_", "PREFIX", "PROGRAM", "COMPILER", "TOOLCHAIN", "LAUNCHER")


def normalize_features(system: str, features: list[str] | tuple[str, ...] | None) -> list[str]:
    """Validate optional feature switches for the detected build system; returns them sorted and de-duplicated."""
    items = sorted({str(f).strip() for f in (features or []) if str(f).strip()})
    if len(items) > 12:
        raise SourceBuildError("En fazla 12 derleme özelliği verilebilir.")
    if not items:
        return []
    if system in ("autotools", "autoreconf"):
        bad = [f for f in items if not _CONFIGURE_FEATURE_RE.fullmatch(f)]
        form = "--enable-X, --disable-X, --with-X[=değer] veya --without-X"
    elif system in ("meson", "cmake"):
        bad = [f for f in items if not _DEFINE_FEATURE_RE.fullmatch(f)
               or any(word in f[2:].split("=", 1)[0].upper() for word in _FORBIDDEN_DEFINES)]
        form = "-DSEÇENEK=değer (kurulum yolu, derleyici ve CMAKE_ ayarları hariç)"
    else:
        raise SourceBuildError(f"{system} derleme sistemi için isteğe bağlı özellik anahtarı desteklenmiyor.")
    if bad:
        raise SourceBuildError(f"Kabul edilmeyen derleme özelliği: {', '.join(bad[:4])}. Biçim: {form}.")
    return items


def build_plan(system: str, src: Path, dest: Path, jobs: int,
               features: list[str] | None = None) -> list[tuple[list[str], bool]]:
    """(argv, needs_network) steps. Only dependency download is networked; it runs no project code."""
    d = str(dest)
    extra = list(features or [])
    if system == "cargo":
        locked = ["--locked"] if (src / "Cargo.lock").is_file() else []
        return [(["cargo", "fetch", *locked], True),
                (["cargo", "build", "--release", "--offline", *locked, "-j", str(jobs)], False)]
    if system == "go":
        return [(["go", "mod", "download"], True),
                (["go", "build", "-trimpath", "-o", d + "/bin/", "./..."], False)]
    if system == "meson":
        return [(["meson", "setup", "_jarvis_build", f"--prefix={d}", "--buildtype=release", *extra], False),
                (["ninja", "-C", "_jarvis_build", "-j", str(jobs)], False),
                (["meson", "install", "-C", "_jarvis_build"], False)]
    if system == "cmake":
        return [(["cmake", "-S", ".", "-B", "_jarvis_build", "-DCMAKE_BUILD_TYPE=Release",
                  f"-DCMAKE_INSTALL_PREFIX={d}", *extra], False),
                (["cmake", "--build", "_jarvis_build", "-j", str(jobs)], False),
                (["cmake", "--install", "_jarvis_build"], False)]
    configure = [(["./configure", f"--prefix={d}", *extra], False), (["make", f"-j{jobs}"], False), (["make", "install"], False)]
    if system == "autoreconf":
        return [(["autoreconf", "-fi"], False), *configure]
    if system == "autotools":
        return configure
    return [(["make", f"-j{jobs}"], False), (["make", "install", f"PREFIX={d}", f"prefix={d}"], False)]


def _sandbox_argv(argv: list[str], src: Path, dest: Path, *, network: bool) -> list[str]:
    bwrap = shutil.which("bwrap")
    if not bwrap:
        raise SourceBuildError("Yalıtılmış derleme için Bubblewrap (bwrap) bulunamadı.")
    nice = shutil.which("nice")
    box = [bwrap, "--die-with-parent", "--new-session"]
    if not network:
        box.append("--unshare-net")
    real_home = Path.home().resolve()
    box += ["--unshare-ipc", "--unshare-pid", "--ro-bind", "/", "/", "--dev", "/dev", "--proc", "/proc",
            "--tmpfs", "/tmp", "--tmpfs", str(real_home)]
    # Expose user-installed rustup/cargo toolchains read-only when present without exposing personal data/keys.
    for tool_dir in (real_home / ".cargo" / "bin", real_home / ".rustup"):
        if tool_dir.is_dir() and not tool_dir.is_symlink():
            box += ["--ro-bind", str(tool_dir), str(tool_dir)]
    box += ["--bind", str(src), str(src), "--bind", str(dest), str(dest), "--chdir", str(src), "--"]
    return ([nice, "-n", "10"] if nice else []) + box + argv


def _build_env(src: Path) -> dict[str, str]:
    home = src / ".jarvis-home"
    home.mkdir(exist_ok=True)
    real_home = Path.home().resolve()
    path_parts = ["/usr/bin", "/bin"]
    cargo_bin = real_home / ".cargo" / "bin"
    if cargo_bin.is_dir():
        path_parts.insert(0, str(cargo_bin))
    env = {
        "PATH": ":".join(path_parts), "HOME": str(home), "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8",
        "CARGO_HOME": str(src / ".jarvis-cargo"), "GOPATH": str(src / ".jarvis-go"),
        "GOMODCACHE": str(src / ".jarvis-go" / "mod"), "GOFLAGS": "-mod=mod", "GOTOOLCHAIN": "local",
        "GOCACHE": str(src / ".jarvis-go" / "cache"), "TMPDIR": "/tmp",
    }
    rustup_home = real_home / ".rustup"
    if rustup_home.is_dir():
        env["RUSTUP_HOME"] = str(rustup_home)
    return env


_DESKTOP_SEARCH_DIRS = ("", "etc", "data", "res", "resources", "misc", "dist", "contrib", "share/applications",
                        "data/applications", "assets", "linux", "packaging")


def _adopt_source_desktop_entries(src: Path, dest: Path) -> list[str]:
    """Projenin kaynak ağacındaki kendi .desktop kaydını (ve simgesini) kuruluma alır.

    Çoğu ``make install`` .desktop dosyasını kurmaz; o zaman Yaver'in genel başlatıcısında dosya argümanı (%F)
    ve MimeType olmaz ve program dosyayla açılamaz. Yalnız Exec'i derlenen bir ikiliyi gösteren kayıtlar alınır;
    şablonlar (.desktop.in) ve başka programlara ait kayıtlar alınmaz. Kurulum zaten bir kayıt taşıyorsa dokunulmaz.
    """
    appdir = dest / "share" / "applications"
    if any(dest.glob("share/applications/*.desktop")):
        return []
    built = {p.name for p in (dest / "bin").glob("*") if p.is_file() and os.access(p, os.X_OK)}
    if not built:
        return []
    adopted: list[str] = []
    seen: set[str] = set()
    for sub in _DESKTOP_SEARCH_DIRS:
        root = src / sub if sub else src
        if not root.is_dir():
            continue
        for path in sorted(root.glob("*.desktop")):
            if not path.is_file() or path.is_symlink() or path.name in seen:
                continue
            try:
                text = path.read_text(encoding="utf-8", errors="replace")[:65536]
            except OSError:
                continue
            exec_line = next((ln.split("=", 1)[1].strip() for ln in text.splitlines()
                              if ln.strip().startswith("Exec=")), "")
            program = Path(exec_line.split()[0].strip('"')).name if exec_line.split() else ""
            if "[Desktop Entry]" not in text or program not in built:
                continue
            appdir.mkdir(parents=True, exist_ok=True)
            (appdir / path.name).write_text(text, encoding="utf-8")
            seen.add(path.name)
            adopted.append(path.name)
            icon = next((ln.split("=", 1)[1].strip() for ln in text.splitlines() if ln.strip().startswith("Icon=")), "")
            if icon and "/" not in icon:
                for ext_name in (".svg", ".png", ".xpm"):
                    found = [p for p in sorted(src.rglob(icon + ext_name))
                             if p.is_file() and not p.is_symlink() and len(p.relative_to(src).parts) <= 5]
                    if found:
                        icondir = dest / "share" / "icons"
                        icondir.mkdir(parents=True, exist_ok=True)
                        shutil.copy2(found[0], icondir / found[0].name)
                        break
    return adopted


def _copy_built_binaries(system: str, src: Path, dest: Path) -> list[str]:
    """Collect executables a build produced when the project has no install step (cargo, plain make)."""
    roots = [src / "target" / "release"] if system == "cargo" else [src, src / "bin", src / "build"]
    bindir = dest / "bin"
    copied = []
    for root in roots:
        if not root.is_dir():
            continue
        for p in sorted(root.iterdir()):
            if not p.is_file() or p.is_symlink() or not os.access(p, os.X_OK) or p.suffix in (".d", ".so", ".sh"):
                continue
            try:
                with p.open("rb") as fh:
                    if fh.read(4) != b"\x7fELF":
                        continue
            except OSError:
                continue
            bindir.mkdir(parents=True, exist_ok=True)
            shutil.copy2(p, bindir / p.name)
            copied.append(p.name)
    return copied


def build_user_release_from_source(repo: str, tag: str = "", **kwargs) -> dict[str, Any]:
    home = kwargs.get("home")
    base = None
    existed = True
    try:
        base = ext._resolve_installed_repo_base(ext.install_root(home), str(repo or "").strip())
        existed = base.exists()
    except Exception:
        pass
    try:
        return _build_user_release_from_source(repo, tag, **kwargs)
    except BaseException:
        # Başarısız ilk kurulum, kendi oluşturduğu boş proje klasörünü geride bırakmaz.
        if base is not None and not existed:
            try:
                base.rmdir()
            except OSError:
                pass
        raise


def _build_user_release_from_source(
    repo: str,
    tag: str = "",
    *,
    read: ext.Reader = ext._fetch,
    home: Path | None = None,
    cancel_event=None,
    runner=subprocess.run,
    which: Callable[[str], str | None] = shutil.which,
    features: list[str] | None = None,
) -> dict[str, Any]:
    repo = str(repo or "").strip()
    requested_features = sorted({str(f).strip() for f in (features or []) if str(f).strip()})
    if not ext.REPO_RE.fullmatch(repo):
        raise SourceBuildError("GitHub deposu 'sahip/depo' biçiminde olmalı.")
    ref = latest_source_ref(repo, read=read) if not tag.strip() else {
        "tag": tag.strip(), "kind": "tag", "page": f"https://github.com/{repo}/releases", "published_at": ""}
    safe_tag = re.sub(r"[^A-Za-z0-9._-]", "_", ref["tag"])[:60]
    if not safe_tag:
        raise SourceBuildError("Geçersiz sürüm etiketi.")
    base = ext._resolve_installed_repo_base(ext.install_root(home), repo)
    dest = base / safe_tag
    previous: Path | None = None
    rebuild = False
    if dest.exists() and (dest / ".yaver-release.json").is_file():
        try:
            installed_features = sorted(json.loads((dest / ".yaver-release.json").read_text(encoding="utf-8"))
                                        .get("features") or [])
        except (OSError, ValueError):
            installed_features = []
        if installed_features == requested_features:
            return ext._finish_install(repo, dest, home=home, extra={"tag": ref["tag"], "already_installed": True,
                                                                     "method": "source", "features": installed_features},
                                       headline=f"{repo} {ref['tag']} zaten kullanıcı alanında kurulu: {dest}.")
        # Same version with other feature switches: rebuild in place (the prefix is compiled in); the old build is
        # parked beside it, restored if the new build fails and moved to the Trash when it succeeds.
        rebuild = True
    url = f"https://codeload.github.com/{repo}/tar.gz/refs/tags/{ref['tag']}"
    data = read(url, MAX_SOURCE_BYTES)
    if cancel_event is not None and cancel_event.is_set():
        raise SourceBuildError("Derleme iptal edildi.")
    digest = hashlib.sha256(data).hexdigest()
    base.mkdir(parents=True, exist_ok=True)
    jobs = max(1, min(8, (os.cpu_count() or 2) - 1))
    log_parts: list[str] = []
    started = time.monotonic()
    with tempfile.TemporaryDirectory(prefix=".jarvis-build-", dir=base) as td:
        work = Path(td)
        archive = work / "source.tar.gz"
        archive.write_bytes(data)
        tree = work / "tree"
        tree.mkdir()
        extract_source(archive, tree)
        tops = [p for p in tree.iterdir() if p.is_dir()]
        src = tops[0] if len(tops) == 1 else tree
        system, tools = detect_build_system(src)
        chosen_features = normalize_features(system, requested_features)
        absent = missing_tools(tools, which)
        if absent:
            pkgs = sorted({_ARCH_PACKAGES.get(t, t) for t in absent})
            raise SourceBuildError(
                f"{system} derlemesi için gerekli araçlar sistemde yok: {', '.join(absent)}. Gerekli paketler: "
                f"{' '.join(pkgs)} (`packages_prepare_install` ile sistem onayıyla kurulabilir; Yaver bunları "
                "kendiliğinden kurmaz).")
        # The final path is compiled into the program (data/locale lookups), so configure and install against it.
        if rebuild:
            previous = dest.with_name(f".{safe_tag}.jarvis-previous-{int(time.time())}")
            dest.rename(previous)
        if dest.exists():
            raise SourceBuildError(f"Hedef klasör zaten var ama Yaver kurulum kaydı taşımıyor: {dest}; dokunulmadı.")
        dest.mkdir(parents=True)
        try:
            env = _build_env(src)
            for argv, network in build_plan(system, src, dest, jobs, chosen_features):
                if cancel_event is not None and cancel_event.is_set():
                    raise SourceBuildError("Derleme iptal edildi.")
                remaining = TOTAL_TIMEOUT_S - (time.monotonic() - started)
                if remaining <= 5:
                    raise SourceBuildError("Derleme toplam süre sınırını aştı.")
                step_started = time.monotonic()
                try:
                    res = runner(_sandbox_argv(argv, src, dest, network=network), capture_output=True, text=True,
                                 timeout=min(STEP_TIMEOUT_S, remaining), check=False, env=env)
                except subprocess.TimeoutExpired as exc:
                    raise SourceBuildError(f"'{' '.join(argv[:3])}' adımı zaman aşımına uğradı.") from exc
                out = ((res.stdout or "") + (res.stderr or ""))[-3000:]
                log_parts.append(f"$ {' '.join(argv)}  ({'ağ açık' if network else 'ağ kapalı'}, "
                                 f"{time.monotonic() - step_started:.1f} sn, çıkış {res.returncode})\n{out}")
                if res.returncode != 0:
                    is_install = argv[:2] in (["make", "install"],) and system == "make"
                    if is_install and _copy_built_binaries(system, src, dest):
                        log_parts.append("Projede kurulum hedefi yok; derlenen ikililer bin/ klasörüne alındı.")
                        continue
                    tail = out.strip().splitlines()[-6:]
                    raise SourceBuildError(f"'{' '.join(argv[:3])}' adımı başarısız (çıkış {res.returncode}): "
                                           + " | ".join(tail)[:600])
            if system == "cargo":
                _copy_built_binaries(system, src, dest)
            adopted = _adopt_source_desktop_entries(src, dest)
            if adopted:
                log_parts.append("Projenin kendi masaüstü kaydı kuruluma alındı: " + ", ".join(adopted))
        except Exception:
            if dest.is_dir() and not (dest / ".yaver-release.json").exists():
                ext._move_to_trash(dest)
            if previous is not None and previous.is_dir() and not dest.exists():
                previous.rename(dest)
            raise
    elapsed = time.monotonic() - started
    if not ext._executables(dest, repo):
        ext._move_to_trash(dest)
        if previous is not None and previous.is_dir():
            previous.rename(dest)
        raise SourceBuildError("Derleme bitti ama kurulumda çalıştırılabilir dosya oluşmadı; kurulum geri alındı.")
    if previous is not None and previous.is_dir():
        ext._move_to_trash(previous)
    manifest = {"repo": repo, "tag": ref["tag"], "method": "source", "build_system": system,
                "source_url": url, "source_sha256": digest, "source_kind": ref["kind"],
                "release_page": ref["page"], "installed_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                "installed_by": "yaver-linux", "build_seconds": round(elapsed, 1), "features": chosen_features}
    (dest / ".yaver-release.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    (dest / ".jarvis-build.log").write_text("\n\n".join(log_parts)[-20000:], encoding="utf-8")
    return ext._finish_install(repo, dest, home=home, extra={
        "tag": ref["tag"], "method": "source", "build_system": system, "source_sha256": digest,
        "build_seconds": round(elapsed, 1), "release_page": ref["page"], "features": chosen_features,
        "rebuilt": previous is not None},
        headline=(f"{repo} {ref['tag']} kaynak kodu ({ref['kind']}, GitHub kaynak arşivi; yayıncı özeti yok, "
                  f"SHA-256 {digest[:16]}… kayda alındı) {system} ile "
                  f"{('özellikler ' + ' '.join(chosen_features) + ' açık, ') if chosen_features else ''}"
                  f"{elapsed:.0f} sn'de ağı kapalı Bubblewrap kum havuzunda derlendi ve kullanıcı alanına kuruldu: {dest}."
                  + (" Aynı sürümün önceki derlemesi Çöp'e taşındı." if previous is not None else "")))
