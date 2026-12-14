"""Read-only discovery of software that is NOT in the official repositories, plus a verified user-space installer.

General, product-agnostic rules (2026-12-12):
- AUR metadata is read through the official AUR RPC; AUR packages are never built automatically (untrusted PKGBUILDs).
  The result carries trust signals (votes, maintainer, out-of-date flag, last update, upstream URL) so the
  model/user can judge.
- Upstream releases are read from the GitHub REST API of the *upstream project* (taken from AUR metadata or an
  explicit ``owner/repo``). URLs written by the model are never downloaded: the installer re-reads the release
  metadata itself and downloads only an asset listed there.
- The user-space installer requires the publisher-provided SHA-256 digest, verifies it, extracts without path
  traversal, links or device files into ``~/.local/opt/yaver-releases/<owner>-<repo>/<tag>`` and never runs the
  program. No root, no system files; removal is moving that folder to the trash.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import tarfile
import tempfile
import time
import zipfile
from pathlib import Path
from typing import Any, Callable
from urllib.parse import quote, urlparse
from urllib.request import Request, urlopen

AUR_RPC = "https://aur.archlinux.org/rpc/v5"
GITHUB_API = "https://api.github.com"
_ALLOWED_HOSTS = {
    "aur.archlinux.org", "api.github.com", "github.com",
    "release-assets.githubusercontent.com", "objects.githubusercontent.com", "codeload.github.com",
}
REPO_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9._-]{0,99})/[A-Za-z0-9._-]{1,100}$")
QUERY_RE = re.compile(r"^[\w .+@-]{2,60}$", re.UNICODE)
_ARCHIVE_SUFFIXES = (".tar.gz", ".tgz", ".tar.xz", ".tar.bz2", ".tar.zst", ".zip", ".appimage")
MAX_ASSET_BYTES = 768 * 1024 * 1024
MAX_EXTRACT_BYTES = 2 * 1024 * 1024 * 1024
MAX_CHECKSUM_ASSET_BYTES = 256 * 1024
_SIGNATURE_SUFFIXES = (".sig", ".asc", ".minisig", ".sign")
INSTALL_ROOT_NAME = "yaver-releases"
_SHA256_RE = re.compile(r"\b([0-9a-fA-F]{64})\b")
_CHECKSUM_NAME_RE = re.compile(
    r"(?:^|[._-])(?:sha256(?:sums?)?|checksums?)(?:[._-]|$|\.txt$|\.asc$)|\.sha256(?:sum)?$",
    re.I,
)

Reader = Callable[[str, int], bytes]


class ExternalSourceError(ValueError):
    pass


def _fetch(url: str, limit: int = 4 * 1024 * 1024) -> bytes:
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.hostname not in _ALLOWED_HOSTS:
        raise ExternalSourceError("Kaynak adresi izinli yayın kaynakları arasında değil.")
    req = Request(url, headers={"User-Agent": "Yaver-Linux/external-sources",
                                "Accept": "application/vnd.github+json, application/json;q=0.9, */*;q=0.5"})
    with urlopen(req, timeout=12) as resp:  # noqa: S310 - https + host allowlist checked above and below
        final = urlparse(resp.geturl())
        if final.scheme != "https" or final.hostname not in _ALLOWED_HOSTS:
            raise ExternalSourceError("Yönlendirilen indirme adresi izinli yayın kaynakları arasında değil.")
        data = resp.read(limit + 1)
    if len(data) > limit:
        raise ExternalSourceError("Kaynak yanıtı boyut sınırını aştı.")
    return data


def _json(url: str, read: Reader) -> Any:
    return json.loads(read(url, 4 * 1024 * 1024).decode("utf-8", "replace"))


def github_repo_from_url(url: str) -> str:
    p = urlparse(str(url or "").strip())
    if p.scheme not in ("http", "https") or (p.hostname or "").lower() not in ("github.com", "www.github.com"):
        return ""
    parts = [x for x in p.path.split("/") if x]
    if len(parts) < 2:
        return ""
    repo = f"{parts[0]}/{parts[1].removesuffix('.git')}"
    return repo if REPO_RE.fullmatch(repo) else ""


def _tokens(text: str) -> list[str]:
    return [t for t in re.split(r"[^a-z0-9]+", str(text or "").casefold()) if len(t) >= 2]


def _score_aur(row: dict[str, Any], query: str) -> float:
    q = query.casefold().strip()
    name = str(row.get("Name") or "").casefold()
    desc = str(row.get("Description") or "").casefold()
    score = 0.0
    if name == q:
        score += 100
    elif name in (f"{q}-bin", f"{q}-git") or name.startswith(q + "-") and "plugin" not in name:
        score += 60
    elif q in name:
        score += 30
    toks = _tokens(q)
    score += 8 * sum(1 for t in toks if t in desc)
    score += min(25.0, float(row.get("NumVotes") or 0) ** 0.5 * 2)
    if row.get("OutOfDate"):
        score -= 25
    if not row.get("Maintainer"):
        score -= 20
    return score


def aur_search(query: str, *, read: Reader = _fetch, limit: int = 6) -> list[dict[str, Any]]:
    q = str(query or "").strip()
    if not QUERY_RE.fullmatch(q):
        raise ExternalSourceError("Geçersiz arama sorgusu.")
    data = _json(f"{AUR_RPC}/search/{quote(q)}?by=name-desc", read)
    rows = [r for r in (data.get("results") or []) if isinstance(r, dict) and r.get("Name")]
    rows.sort(key=lambda r: -_score_aur(r, q))
    out = []
    for r in rows[:max(1, min(12, limit))]:
        out.append({
            "name": str(r.get("Name")),
            "version": str(r.get("Version") or ""),
            "description": str(r.get("Description") or "")[:240],
            "upstream_url": str(r.get("URL") or ""),
            "upstream_github": github_repo_from_url(str(r.get("URL") or "")),
            "votes": int(r.get("NumVotes") or 0),
            "popularity": round(float(r.get("Popularity") or 0.0), 3),
            "maintainer": str(r.get("Maintainer") or ""),
            "orphaned": not r.get("Maintainer"),
            "out_of_date": bool(r.get("OutOfDate")),
            "last_modified": time.strftime("%Y-%m-%d", time.gmtime(int(r.get("LastModified") or 0))) if r.get("LastModified") else "",
            "aur_page": f"https://aur.archlinux.org/packages/{quote(str(r.get('Name')))}",
        })
    return out


def _host_arch() -> str:
    m = os.uname().machine.lower()
    return {"amd64": "x86_64", "aarch64": "aarch64", "arm64": "aarch64"}.get(m, m)


def asset_score(name: str, arch: str | None = None) -> int:
    """Score a release asset for this Linux host; <0 means unsuitable."""
    n = name.casefold()
    arch = arch or _host_arch()
    if not n.endswith(_ARCHIVE_SUFFIXES):
        return -1
    # Reject distro package files (e.g. Arch .pkg.tar.zst, .deb, .rpm, .apk) and metadata/debug archives
    if any(n.endswith(sfx) for sfx in (".pkg.tar.zst", ".pkg.tar.xz", ".pkg.tar.gz", ".sbom.json", ".sigstore.json")):
        return -1
    if any(x in n for x in ("windows", "win-", "win64", "win32", "-win.", "-w64", "_w64", "mingw",
                            "darwin", "macos", "osx", ".dmg", ".msi",
                            "source", "-src", "symbols", "debug")):
        return -1
    x64 = ("x64", "x86_64", "amd64", "x86-64")
    arm64 = ("arm64", "aarch64")
    foreign_arch = (
        "armv5", "armv6", "armv7", "armhf", "armel", "-arm.", "_arm.", "-arm-", "_arm_", "linux-arm", "linux_arm",
        "arm32", "armeabi", "i386", "i686", "-386.", "_386.", "-386-", "_386_",
        "mips", "mips64", "mipsel", "mipsle", "riscv", "ppc", "powerpc", "s390", "loong",
    )
    is_arm64 = any(t in n for t in arm64)
    # Word-size-only names ("Linux-64bit", "linux_32-bit", "x86.tar.gz") name the PC architecture family.
    generic64 = bool(re.search(r"(?<![a-z0-9])64[-_ ]?bits?(?![a-z0-9])", n))
    generic32 = bool(re.search(r"(?<![a-z0-9])(?:32[-_ ]?bits?|x86(?![-_]?64))(?![a-z0-9])", n))
    if generic32 and not any(t in n for t in x64) and not is_arm64:
        return -1
    is_x64 = any(t in n for t in x64) or (generic64 and not is_arm64)
    is_foreign = any(t in n for t in foreign_arch)
    if is_foreign:
        return -1
    if arch == "x86_64" and is_arm64 and not is_x64:
        return -1
    if arch == "aarch64" and is_x64 and not is_arm64:
        return -1
    score = 10
    if "linux" in n:
        score += 40
    if (arch == "x86_64" and is_x64) or (arch == "aarch64" and is_arm64):
        score += 30
    if "musl" in n:
        score -= 5
    if "generic" in n or "portable" in n:
        score += 5
    return score


def _parse_checksum_manifest(text: str, asset_names: set[str], *, single_target: str = "") -> dict[str, str]:
    """Extract verified SHA-256 digests keyed by exact asset filename from publisher checksum text."""
    found: dict[str, str] = {}
    lines = [ln.strip() for ln in text.splitlines() if ln.strip() and not ln.lstrip().startswith("#")]
    if single_target and len(lines) == 1:
        m = _SHA256_RE.search(lines[0])
        if m:
            found[single_target] = m.group(1).lower()
            return found
    for ln in lines:
        # Format 1: "<64-hex>  filename" or "<64-hex> *./filename"
        m = re.match(r"^([0-9a-fA-F]{64})\s+[*]?(.+?)$", ln)
        if m:
            digest = m.group(1).lower()
            raw_name = m.group(2).strip().strip('"').strip("'")
            base = Path(raw_name.replace("\\", "/")).name
            if base in asset_names:
                found[base] = digest
                continue
        # Format 2: "SHA256 (filename) = <64-hex>"
        m2 = re.match(r"^SHA256\s*\((.+?)\)\s*=\s*([0-9a-fA-F]{64})$", ln, re.I)
        if m2:
            base = Path(m2.group(1).strip().replace("\\", "/")).name
            if base in asset_names:
                found[base] = m2.group(2).lower()
    return found


def _populate_sibling_checksums(assets: list[dict[str, Any]], *, read: Reader) -> None:
    """Fill missing SHA-256 digests from publisher checksum files in the exact same GitHub release."""
    missing = {a["name"] for a in assets if a["linux_score"] >= 0 and not a["sha256"]}
    if not missing:
        return
    checksum_assets: list[tuple[int, dict[str, Any], str]] = []
    for a in assets:
        name = a["name"]
        size = int(a.get("size") or 0)
        if size <= 0 or size > MAX_CHECKSUM_ASSET_BYTES:
            continue
        low = name.casefold()
        # Exact per-asset sidecar e.g. "tool-linux-x64.tar.gz.sha256"
        direct_target = ""
        for target in missing:
            if low in (f"{target.casefold()}.sha256", f"{target.casefold()}.sha256sum", f"{target.casefold()}.sha256.txt"):
                direct_target = target
                break
        if direct_target:
            checksum_assets.append((0, a, direct_target))
        elif _CHECKSUM_NAME_RE.search(name) and not low.endswith((".sig", ".asc", ".gpg", ".minisig")):
            checksum_assets.append((1, a, ""))
    checksum_assets.sort(key=lambda item: (item[0], item[1]["size"]))
    fetched = 0
    for _prio, ca, direct_target in checksum_assets:
        if not missing or fetched >= 3:
            break
        try:
            raw = read(ca["download_url"], MAX_CHECKSUM_ASSET_BYTES).decode("utf-8", "replace")
            fetched += 1
        except Exception:
            continue
        parsed = _parse_checksum_manifest(raw, missing, single_target=direct_target)
        for a in assets:
            if a["name"] in parsed and not a["sha256"]:
                a["sha256"] = parsed[a["name"]]
                a["sha256_source"] = ca["name"]
                missing.discard(a["name"])


def github_search_repos(query: str, *, read: Reader = _fetch, limit: int = 4) -> list[dict[str, Any]]:
    q = str(query or "").strip()
    if not QUERY_RE.fullmatch(q):
        return []
    data = _json(f"{GITHUB_API}/search/repositories?q={quote(q)}&sort=stars&order=desc&per_page={max(1, min(6, limit))}", read)
    out: list[dict[str, Any]] = []
    for item in (data.get("items") or [])[:limit]:
        if not isinstance(item, dict):
            continue
        full = str(item.get("full_name") or "").strip()
        if not REPO_RE.fullmatch(full) or item.get("archived") or item.get("disabled"):
            continue
        out.append({
            "repo": full,
            "stars": int(item.get("stargazers_count") or 0),
            "description": str(item.get("description") or "")[:200],
            "language": str(item.get("language") or ""),
            "url": str(item.get("html_url") or f"https://github.com/{full}"),
        })
    return out


def github_repo_info(repo: str, *, read: Reader = _fetch) -> dict[str, Any]:
    """Trust signals for an upstream repository: license, activity, popularity, archive state."""
    repo = str(repo or "").strip()
    if not REPO_RE.fullmatch(repo):
        raise ExternalSourceError("GitHub deposu 'sahip/depo' biçiminde olmalı.")
    data = _json(f"{GITHUB_API}/repos/{repo}", read)
    if not isinstance(data, dict) or not data.get("full_name"):
        raise ExternalSourceError("Depo bilgisi okunamadı.")
    lic = data.get("license") if isinstance(data.get("license"), dict) else {}
    owner = data.get("owner") if isinstance(data.get("owner"), dict) else {}
    return {
        "repo": str(data.get("full_name")),
        "description": str(data.get("description") or "")[:200],
        "license": str(lic.get("spdx_id") or lic.get("name") or "belirtilmemiş"),
        "stars": int(data.get("stargazers_count") or 0),
        "forks": int(data.get("forks_count") or 0),
        "open_issues": int(data.get("open_issues_count") or 0),
        "archived": bool(data.get("archived")),
        "fork": bool(data.get("fork")),
        "owner_type": str(owner.get("type") or ""),
        "created_at": str(data.get("created_at") or "")[:10],
        "pushed_at": str(data.get("pushed_at") or "")[:10],
        "homepage": str(data.get("homepage") or "")[:200],
        "url": str(data.get("html_url") or f"https://github.com/{repo}"),
    }


def _repo_info_line(info: dict[str, Any]) -> str:
    flags = []
    if info.get("archived"):
        flags.append("ARŞİVLENMİŞ (bakımı bitmiş)")
    if info.get("fork"):
        flags.append("çatal depo (asıl proje olmayabilir)")
    return (f"• Depo güvenilirlik işaretleri: {info['repo']} · lisans {info['license']} · {info['stars']} yıldız · "
            f"{info['forks']} çatal · son kod gönderimi {info['pushed_at'] or '?'} · oluşturulma {info['created_at'] or '?'}"
            f" · sahip türü {info['owner_type'] or '?'}" + (f" · {', '.join(flags)}" if flags else "")
            + f" · {info['url']}")


def github_latest_release(repo: str, *, read: Reader = _fetch) -> dict[str, Any]:
    repo = str(repo or "").strip()
    if not REPO_RE.fullmatch(repo):
        raise ExternalSourceError("GitHub deposu 'sahip/depo' biçiminde olmalı.")
    try:
        rel = _json(f"{GITHUB_API}/repos/{repo}/releases/latest", read)
    except ExternalSourceError:
        rels = _json(f"{GITHUB_API}/repos/{repo}/releases?per_page=8", read)
        if isinstance(rels, list):
            rel = next((r for r in rels if isinstance(r, dict) and r.get("tag_name") and not r.get("draft") and not r.get("prerelease") and (r.get("assets") or [])), {})
        else:
            rel = {}
    if not isinstance(rel, dict) or not rel.get("tag_name") or rel.get("draft"):
        raise ExternalSourceError("Projenin yayımlanmış kararlı bir sürümü bulunamadı.")
    # GitHub repo names are case-insensitive; canonicalize from official html_url when present.
    html_url = str(rel.get("html_url") or "")
    canonical_repo = repo
    m_repo = re.match(r"^https://github\.com/([A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+)/releases/", html_url)
    if m_repo and m_repo.group(1).casefold() == repo.casefold():
        canonical_repo = m_repo.group(1)
    dl_prefix_cf = f"https://github.com/{canonical_repo}/releases/download/".casefold()
    assets = []
    for a in rel.get("assets") or []:
        name = str(a.get("name") or "")
        url = str(a.get("browser_download_url") or "")
        if not url.casefold().startswith(dl_prefix_cf):
            continue
        digest = str(a.get("digest") or "")
        assets.append({
            "name": name, "size": int(a.get("size") or 0), "download_url": url,
            "sha256": digest.removeprefix("sha256:") if digest.startswith("sha256:") else "",
            "linux_score": asset_score(name),
        })
    _populate_sibling_checksums(assets, read=read)
    suitable = sorted(
        (x for x in assets if x["linux_score"] >= 0),
        key=lambda x: (not bool(x["sha256"]), -x["linux_score"]),
    )
    return {
        "repo": canonical_repo,
        "tag": str(rel.get("tag_name")),
        "published_at": str(rel.get("published_at") or "")[:10],
        "prerelease": bool(rel.get("prerelease")),
        "release_page": html_url or f"https://github.com/{canonical_repo}/releases",
        "assets": assets,
        "recommended_asset": suitable[0]["name"] if suitable else "",
    }


def discover_external_sources(query: str, *, repo: str = "", read: Reader = _fetch) -> dict[str, Any]:
    q = str(query or "").strip()
    aur: list[dict[str, Any]] = []
    github_candidates: list[dict[str, Any]] = []
    errors: list[str] = []
    if q:
        try:
            aur = aur_search(q, read=read)
        except Exception as exc:  # network/RPC failures are reported, not hidden
            errors.append(f"AUR sorgusu yapılamadı: {exc}")
    target_repo = repo.strip()
    if not target_repo:
        target_repo = next((r["upstream_github"] for r in aur if r["upstream_github"]), "")
    if not target_repo and q:
        try:
            github_candidates = github_search_repos(q, read=read)
            if github_candidates:
                target_repo = github_candidates[0]["repo"]
        except Exception as exc:
            errors.append(f"GitHub depo araması yapılamadı: {exc}")
    release: dict[str, Any] | None = None
    repo_info: dict[str, Any] | None = None
    if target_repo:
        try:
            repo_info = github_repo_info(target_repo, read=read)
        except Exception as exc:
            errors.append(f"Depo bilgisi okunamadı ({target_repo}): {exc}")
        try:
            release = github_latest_release(target_repo, read=read)
        except Exception as exc:
            errors.append(f"Üst akış GitHub sürümü okunamadı ({target_repo}): {exc}")
    lines = [f"Resmî depo dışı kaynak incelemesi: '{q or target_repo}'"]
    if aur:
        lines.append("• AUR (topluluk paketi; otomatik derlenmez, PKGBUILD incelemesi gerekir):")
        for r in aur[:4]:
            flags = []
            if r["out_of_date"]:
                flags.append("güncel değil işaretli")
            if r["orphaned"]:
                flags.append("bakımcısız")
            lines.append(f"  - {r['name']} {r['version']} · {r['votes']} oy · son güncelleme {r['last_modified']}"
                         + (f" · {', '.join(flags)}" if flags else "") + f" · {r['description'][:90]}")
    elif q:
        lines.append("• AUR: eşleşme yok veya sorgulanamadı.")
    if github_candidates:
        lines.append("• GitHub üst akış depo adayları:")
        for gc in github_candidates[:3]:
            lines.append(f"  - {gc['repo']} ({gc['stars']} yıldız) · {gc['description'][:100]}")
    if repo_info:
        lines.append(_repo_info_line(repo_info))
    if release:
        rec = release["recommended_asset"]
        rec_row = next((a for a in release["assets"] if a["name"] == rec), None)
        lines.append(f"• Resmî üst akış sürümü: {release['repo']} {release['tag']} ({release['published_at']}) "
                     f"{release['release_page']}")
        if rec_row:
            sz_mb = max(0.1, round(rec_row['size'] / (1024 * 1024), 1)) if rec_row['size'] else 0
            sha_note = (
                f"yayıncı SHA-256 özeti var ({rec_row.get('sha256_source') or 'GitHub digest'})"
                if rec_row["sha256"] else "yayıncı SHA-256 özeti YOK"
            )
            lines.append(f"  Bu makineye uygun dosya: {rec} ({sz_mb} MiB) · {sha_note}")
            others = [a for a in release["assets"] if a["linux_score"] >= 0 and a["name"] != rec][:5]
            if others:
                lines.append("  Diğer uygun dosyalar (AppImage/arşiv; grafik uygulama için uygun olanı seç): "
                             + "; ".join(f"{a['name']} ({max(0.1, round(a['size'] / 1048576, 1))} MiB, "
                                         f"{'özet var' if a['sha256'] else 'özet yok'})" for a in others))
            sigs = [a["name"] for a in release["assets"] if a["name"].casefold().endswith(_SIGNATURE_SUFFIXES)]
            if sigs:
                lines.append(f"  İmza dosyaları: {', '.join(sigs[:4])} (kurulumda yayıncı anahtarıyla doğrulanmaya çalışılır)")
        else:
            lines.append("  Bu makineye uygun hazır Linux dosyası yok: kaynak koddan derleme gerekebilir "
                         "(`packages_build_user_release_from_source`).")
    elif target_repo:
        lines.append("  Yayımlanmış sürüm bulunamadı; etiketten kaynak derleme düşünülebilir "
                     "(`packages_build_user_release_from_source`).")
    lines.append("• Güvenli kurulum yolu: yayıncı özeti olan resmî sürüm dosyası (arşiv veya AppImage) kullanıcı alanına "
                 "(~/.local/opt) onayla kurulur (`packages_install_user_release`); root gerekmez, kurulumda program "
                 "çalıştırılmaz, grafik uygulamalar KDE menüsüne eklenir. Hazır dosya yoksa "
                 "`packages_build_user_release_from_source` çevrimdışı kum havuzunda derler; güncelleme "
                 "`packages_update_user_release`, kaldırma `packages_remove_user_release`.")
    return {
        "ok": bool(aur or release or github_candidates or repo_info),
        "verified": True,
        "query": q,
        "aur": aur,
        "github_candidates": github_candidates,
        "release": release,
        "repo_info": repo_info,
        "errors": errors,
        "summary": "\n".join(lines + [f"• Uyarı: {e}" for e in errors]),
    }


# ---------------------------------------------------------------- user-space install


def install_root(home: Path | None = None) -> Path:
    return (home or Path.home()) / ".local" / "opt" / INSTALL_ROOT_NAME


def _safe_member_path(dest: Path, name: str) -> Path:
    clean = name.replace("\\", "/")
    if clean.startswith("/") or any(part == ".." for part in clean.split("/")):
        raise ExternalSourceError(f"Arşivde güvenli olmayan yol var: {name[:80]}")
    target = (dest / clean).resolve()
    if not str(target).startswith(str(dest.resolve()) + os.sep) and target != dest.resolve():
        raise ExternalSourceError(f"Arşivde hedef dışına çıkan yol var: {name[:80]}")
    return target


def _extract(archive: Path, dest: Path, asset_name: str) -> int:
    total = 0
    n = asset_name.casefold()
    if n.endswith(".appimage"):
        target = dest / asset_name
        shutil.copyfile(archive, target)
        os.chmod(target, 0o755)
        return target.stat().st_size
    if n.endswith(".zip"):
        with zipfile.ZipFile(archive) as zf:
            for info in zf.infolist():
                mode = (info.external_attr >> 16) & 0o177777
                if stat.S_ISLNK(mode):
                    raise ExternalSourceError("Arşivde sembolik bağlantı var; güvenli çıkarılamadı.")
                target = _safe_member_path(dest, info.filename)
                if info.is_dir():
                    target.mkdir(parents=True, exist_ok=True)
                    continue
                total += info.file_size
                if total > MAX_EXTRACT_BYTES:
                    raise ExternalSourceError("Arşiv açıldığında boyut sınırını aşıyor.")
                target.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(info) as src, open(target, "wb") as out:
                    shutil.copyfileobj(src, out)
                perm = mode & 0o777
                os.chmod(target, (perm & 0o755) if perm else 0o644)
        return total
    mode = (
        "r:gz" if n.endswith((".tar.gz", ".tgz"))
        else "r:xz" if n.endswith(".tar.xz")
        else "r:bz2" if n.endswith(".tar.bz2")
        else "r:zst" if n.endswith(".tar.zst")
        else None
    )
    if mode is None:
        raise ExternalSourceError("Bu arşiv türü güvenli çıkarıcıda desteklenmiyor.")
    with tarfile.open(archive, mode) as tf:
        for m in tf.getmembers():
            if m.issym() or m.islnk() or m.isdev() or m.isfifo():
                raise ExternalSourceError("Arşivde bağlantı veya aygıt dosyası var; güvenli çıkarılamadı.")
            target = _safe_member_path(dest, m.name)
            if m.isdir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            total += m.size
            if total > MAX_EXTRACT_BYTES:
                raise ExternalSourceError("Arşiv açıldığında boyut sınırını aşıyor.")
            target.parent.mkdir(parents=True, exist_ok=True)
            src = tf.extractfile(m)
            if src is None:
                continue
            with src, open(target, "wb") as out:
                shutil.copyfileobj(src, out)
            os.chmod(target, m.mode & 0o755 or 0o644)
    return total


_SHARED_LIB_RE = re.compile(r"\.(?:so(?:\.\d+)*|dll|dylib)$|\.sh~$", re.I)


def _inside(path: Path, root: Path) -> bool:
    try:
        resolved = path.resolve()
    except OSError:
        return False
    root_r = root.resolve()
    return resolved == root_r or str(resolved).startswith(str(root_r) + os.sep)


def _executables(dest: Path, repo: str) -> list[str]:
    name_hint = repo.split("/")[-1].casefold()
    entry = embedded_desktop_entry(dest)
    exec_name = Path(entry.get("Exec_program", "")).name.casefold() if entry else ""
    found = []
    for p in dest.rglob("*"):
        if (p.is_file() and os.access(p, os.X_OK) and not _SHARED_LIB_RE.search(p.name)
                and _inside(p, dest) and not p.name.startswith((".yaver", ".jarvis"))):
            found.append(p)
    # An extracted AppImage starts through AppRun (it sets up the bundled environment); otherwise the program the
    # package's own desktop entry names, then the repository-named binary, then the shallowest executable.
    found.sort(key=lambda p: (p.name != "AppRun" or p.parent.name != _APPIMAGE_ROOT,
                              not exec_name or p.name.casefold() != exec_name,
                              name_hint not in p.name.casefold(), len(p.parts), p.name))
    return [str(p) for p in found[:6]]


def install_user_release(repo: str, asset: str = "", *, read: Reader = _fetch, home: Path | None = None,
                         cancel_event=None) -> dict[str, Any]:
    rel = github_latest_release(repo, read=read)
    chosen = asset.strip() or rel["recommended_asset"]
    row = next((a for a in rel["assets"] if a["name"] == chosen), None)
    if row is None:
        raise ExternalSourceError(f"'{chosen}' bu sürümün resmî dosyaları arasında yok.")
    if row["linux_score"] < 0:
        raise ExternalSourceError(f"'{chosen}' bu Linux makinesine uygun bir arşiv değil.")
    if not re.fullmatch(r"[0-9a-f]{64}", row["sha256"]):
        raise ExternalSourceError("Yayıncı bu dosya için SHA-256 özeti yayımlamamış; doğrulanamayan dosya kurulmaz.")
    if row["size"] > MAX_ASSET_BYTES:
        raise ExternalSourceError("Dosya boyut sınırını aşıyor.")
    safe_tag = re.sub(r"[^A-Za-z0-9._-]", "_", rel["tag"])[:60]
    canonical_repo = str(rel.get("repo") or repo)
    base = _resolve_installed_repo_base(install_root(home), canonical_repo)
    repo = canonical_repo
    dest = base / safe_tag
    if dest.exists():
        # Re-running the install on an existing version rebuilds its launcher and menu entry, so a launcher written
        # by an older, weaker detection (e.g. a GUI marked as terminal program) is repaired without a download.
        return _finish_install(repo, dest, home=home, extra={"tag": rel["tag"], "verified": True,
                                                             "already_installed": True},
                               headline=f"{repo} {rel['tag']} zaten kullanıcı alanında kurulu: {dest}; başlatıcı ve menü kaydı yenilendi.")
    base.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".jarvis-dl-", dir=base) as td:
        tmp_file = Path(td) / "asset"
        data = read(row["download_url"], MAX_ASSET_BYTES)
        if cancel_event is not None and cancel_event.is_set():
            raise ExternalSourceError("Kurulum iptal edildi.")
        got = hashlib.sha256(data).hexdigest()
        if got != row["sha256"]:
            raise ExternalSourceError("İndirilen dosyanın SHA-256 özeti yayıncının özetiyle eşleşmedi; kurulmadı.")
        signature = verify_release_signature(rel, chosen, data, read=read)
        if signature["status"] == "bad":
            raise ExternalSourceError(f"Yayıncı imzası geçersiz ({signature['detail']}); dosya kurulmadı.")
        tmp_file.write_bytes(data)
        staging = Path(td) / "extract"
        staging.mkdir()
        size = _extract(tmp_file, staging, chosen)
        appimage = unpack_appimage(staging, chosen) if chosen.casefold().endswith(".appimage") else None
        os.replace(staging, dest)
    manifest = {"repo": repo, "tag": rel["tag"], "asset": chosen, "sha256": row["sha256"],
                "release_page": rel["release_page"], "installed_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                "installed_by": "yaver-linux", "method": "release", "signature": signature["status"]}
    (dest / ".yaver-release.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    return _finish_install(repo, dest, home=home, extra={
        "tag": rel["tag"], "asset": chosen, "sha256": row["sha256"], "extracted_bytes": size,
        "release_page": rel["release_page"], "signature": signature, "appimage": appimage,
    }, headline=(f"{repo} {rel['tag']} resmî sürümü ({chosen}) SHA-256 doğrulandı ve kullanıcı alanına kuruldu: {dest}. "
                 + signature["note"] + " " + (appimage or {}).get("note", "")))


def _finish_install(repo: str, dest: Path, *, home: Path | None, extra: dict[str, Any], headline: str) -> dict[str, Any]:
    """Shared tail of every user-space install: launcher, KDE menu refresh, compatibility check, summary."""
    exes = _executables(dest, repo)
    launcher = ensure_launcher(repo, dest, exes, home=home)
    menu = refresh_application_menu(home) if launcher.get("launcher") else {}
    deps = missing_libraries(dest, exes[:3])
    dep_note = (f"UYUMLULUK: şu kütüphaneler sistemde ve pakette yok, program açılmayabilir: {', '.join(deps[:8])}. "
                if deps else "Bağımlılık denetimi: gerekli paylaşımlı kütüphaneler sistemde veya pakette mevcut. ")
    return {
        "ok": True, "verified": True, "path": str(dest), "executables": exes, "missing_libraries": deps,
        **extra, **launcher, **menu,
        "summary": (headline.strip() + " "
                    + (f"Çalıştırılabilir dosya: {exes[0]}. " if exes else "Çalıştırılabilir dosya bulunamadı. ")
                    + dep_note + "Kurulum sırasında program çalıştırılmadı. " + _launcher_note(launcher)
                    + (menu.get("menu_note", "") + " " if menu else "")
                    + "Güncellemek için `packages_update_user_release`, kaldırmak için `packages_remove_user_release`."),
    }


# A user-space release is a first-class installed program: it gets a per-user menu launcher so the
# ordinary `desktop_launch_app` path can start and verify it (2026-12-12 live: without one the agent
# fell back to screen control and typed the binary path into a terminal — 41 calls, ~778k tokens).
_GUI_LIB_MARKERS = (b"libgtk-", b"libQt5", b"libQt6", b"libX11.so", b"libwayland-client", b"libSDL2", b"libglfw",
                    b"libEGL.so", b"libvulkan.so", b"electron", b"wl_display_connect", b"XOpenDisplay")
_GUI_SCAN_LIMIT = 512 * 1024 * 1024


def _looks_graphical(exe: Path) -> bool:
    # Engines such as Godot dlopen X11/Wayland at run time (no DT_NEEDED entry) and keep those names deep inside
    # large binaries, so the whole file is streamed in chunks with an overlap instead of reading only its head.
    overlap = max(len(m) for m in _GUI_LIB_MARKERS)
    tail = b""
    read = 0
    try:
        with exe.open("rb") as fh:
            while read < _GUI_SCAN_LIMIT:
                chunk = fh.read(8 * 1024 * 1024)
                if not chunk:
                    return False
                read += len(chunk)
                window = tail + chunk
                if any(marker in window for marker in _GUI_LIB_MARKERS):
                    return True
                tail = window[-overlap:]
    except OSError:
        return False
    return False


def _launcher_id(repo: str) -> str:
    return "yaver-release-" + re.sub(r"[^a-z0-9-]+", "-", repo.casefold().replace("/", "-")).strip("-")[:80]


def _launcher_path(repo: str, home: Path | None = None) -> Path:
    return (home or Path.home()) / ".local" / "share" / "applications" / f"{_launcher_id(repo)}.desktop"


def _desktop_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace("\n", " ").replace("\r", " ")


_APPIMAGE_ROOT = "squashfs-root"
_DESKTOP_FIELD_CODES = ("%U", "%u", "%F", "%f")


def embedded_desktop_entry(dest: Path) -> dict[str, str]:
    """The package's own [Desktop Entry] (AppImage root, share/applications or top level), if it ships one."""
    candidates: list[Path] = []
    for pattern in (f"{_APPIMAGE_ROOT}/*.desktop", "*/share/applications/*.desktop", "share/applications/*.desktop",
                    "*.desktop", "*/*.desktop"):
        candidates.extend(p for p in sorted(dest.glob(pattern)) if p.is_file() and _inside(p, dest))
    hidden: dict[str, str] = {}
    for path in candidates:
        try:
            text = path.read_text(encoding="utf-8", errors="replace")[:65536]
        except OSError:
            continue
        entry: dict[str, str] = {}
        in_main = False
        for line in text.splitlines():
            line = line.strip()
            if line.startswith("["):
                in_main = line == "[Desktop Entry]"
                continue
            if in_main and "=" in line and not line.startswith("#"):
                key, _, value = line.partition("=")
                key = key.strip()
                if key in ("Name", "GenericName", "Comment", "Icon", "Categories", "Terminal", "Exec", "MimeType",
                           "Keywords", "StartupWMClass", "Type", "NoDisplay"):
                    entry.setdefault(key, value.strip())
        if entry.get("Type", "Application") != "Application" or not entry.get("Name"):
            continue
        exec_parts = entry.get("Exec", "").split()
        entry["Exec_program"] = exec_parts[0].strip('"') if exec_parts else ""
        entry["Exec_codes"] = " ".join(c for c in exec_parts[1:] if c in _DESKTOP_FIELD_CODES)
        entry["_file"] = str(path)
        if entry.get("NoDisplay", "").lower() == "true":
            # Gizli kayıt (ör. yalnız dosyayla açılan görüntüleyiciler) yalnız görünen kayıt yoksa kullanılır;
            # Exec alan kodu ve MimeType buradan gelir, Yaver'in kendi başlatıcısı menüde görünür kalır.
            hidden = hidden or entry
            continue
        return entry
    return hidden


def _resolve_icon(dest: Path, icon: str) -> str:
    """Absolute icon path inside the install tree for an entry's Icon name (largest raster or a scalable one)."""
    icon = str(icon or "").strip()
    if not icon:
        return ""
    if icon.startswith("/"):
        cand = Path(icon)
        return str(cand) if cand.is_file() and _inside(cand, dest) else ""
    best: tuple[int, str] = (-1, "")
    for ext_name in (".svg", ".png", ".xpm"):
        for p in dest.rglob(icon + ext_name):
            if not p.is_file() or not _inside(p, dest):
                continue
            size = 100000 if ext_name == ".svg" else max((int(x) for x in re.findall(r"(\d{2,4})x\1", str(p))), default=0)
            if size == 0:
                try:
                    size = min(99999, p.stat().st_size // 1024)
                except OSError:
                    size = 0
            if size > best[0]:
                best = (size, str(p))
    if not best[1]:
        diricon = dest / _APPIMAGE_ROOT / ".DirIcon"
        if diricon.is_file() and _inside(diricon, dest):
            return str(diricon.resolve())
    return best[1]


def ensure_launcher(repo: str, dest: Path, exes: list[str], *, home: Path | None = None) -> dict[str, Any]:
    if not exes:
        return {"launcher": "", "launcher_name": ""}
    exe = Path(exes[0])
    entry = embedded_desktop_entry(dest)
    name = entry.get("Name") or repo.split("/")[-1]
    if entry:
        # Desktop Entry spec: Terminal defaults to false. A packaged entry describes the program authoritatively.
        terminal = entry.get("Terminal", "false").strip().lower() == "true"
    else:
        terminal = not _looks_graphical(exe)
    icon = _resolve_icon(dest, entry.get("Icon", ""))
    path = _launcher_path(repo, home)
    exec_arg = '"' + str(exe).replace('"', "") + '"'
    if entry.get("Exec_codes"):
        exec_arg += " " + entry["Exec_codes"]
    comment = entry.get("Comment") or entry.get("GenericName") or ""
    categories = entry.get("Categories") or "Utility;"
    lines = [
        "[Desktop Entry]", "Type=Application",
        f"Name={_desktop_escape(name)}",
        f"Comment={_desktop_escape((comment + ' · ') if comment else '')}{_desktop_escape(repo)} resmî sürümü "
        "(Yaver kullanıcı alanı kurulumu)",
        f"Exec={exec_arg}", f"Path={exe.parent}", f"Terminal={'true' if terminal else 'false'}",
        f"Categories={_desktop_escape(categories)}",
    ]
    if entry.get("GenericName"):
        lines.append(f"GenericName={_desktop_escape(entry['GenericName'])}")
    if icon:
        lines.append(f"Icon={_desktop_escape(icon)}")
    for key in ("MimeType", "Keywords", "StartupWMClass"):
        if entry.get(key):
            lines.append(f"{key}={_desktop_escape(entry[key])}")
    lines.append("X-Yaver-Release=" + _desktop_escape(repo))
    body = "\n".join(lines) + "\n"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if not path.exists() or path.read_text(encoding="utf-8") != body:
            path.write_text(body, encoding="utf-8")
    except OSError:
        return {"launcher": "", "launcher_name": ""}
    return {"launcher": str(path), "launcher_name": name, "launcher_terminal": terminal, "launcher_icon": icon}


def refresh_application_menu(home: Path | None = None, *, runner=subprocess.run) -> dict[str, Any]:
    """Make a new per-user launcher visible in the KDE application menu now (desktop database + KService cache)."""
    apps = (home or Path.home()) / ".local" / "share" / "applications"
    done = []
    for argv in (["update-desktop-database", "-q", str(apps)], ["kbuildsycoca6"]):
        tool = shutil.which(argv[0])
        if not tool or (home is not None and argv[0] == "kbuildsycoca6"):
            continue
        try:
            res = runner([tool, *argv[1:]], capture_output=True, text=True, timeout=60, check=False)
        except (OSError, subprocess.TimeoutExpired):
            continue
        if res.returncode == 0:
            done.append(argv[0])
    return {"menu_refreshed": done,
            "menu_note": ("KDE uygulama menüsü yenilendi." if "kbuildsycoca6" in done
                          else "Menü kaydı yazıldı; KDE menüsü bir sonraki taramada görür." if done else "")}


def unpack_appimage(staging: Path, asset_name: str, *, runner=subprocess.run) -> dict[str, Any]:
    """Unpack an AppImage once, offline and sandboxed, so it runs without FUSE and exposes its desktop entry/icon.

    The AppImage runtime's own `--appimage-extract` runs inside Bubblewrap with no network and only the staging
    folder writable. If that fails the AppImage file stays and runs through its extract-and-run mode instead.
    """
    image = staging / asset_name
    bwrap = shutil.which("bwrap")
    note_fallback = ("AppImage açılamadı; dosya olduğu gibi bırakıldı (FUSE yoksa APPIMAGE_EXTRACT_AND_RUN ile açılır).")
    if not bwrap or not image.is_file():
        return {"unpacked": False, "note": note_fallback}
    argv = [bwrap, "--unshare-all", "--die-with-parent", "--new-session", "--ro-bind", "/", "/", "--dev", "/dev",
            "--proc", "/proc", "--tmpfs", "/tmp", "--bind", str(staging), str(staging), "--chdir", str(staging),
            "--", str(image), "--appimage-extract"]
    try:
        res = runner(argv, capture_output=True, text=True, timeout=180, check=False,
                     env={"PATH": "/usr/bin:/bin", "HOME": "/tmp", "LANG": "C.UTF-8"})
    except (OSError, subprocess.TimeoutExpired):
        return {"unpacked": False, "note": note_fallback}
    root = staging / _APPIMAGE_ROOT
    apprun = root / "AppRun"
    if res.returncode != 0 or not apprun.exists() or not _inside(apprun, staging):
        return {"unpacked": False, "note": note_fallback}
    image.unlink()
    return {"unpacked": True,
            "note": "AppImage çevrimdışı kum havuzunda açıldı; FUSE gerekmeden AppRun ile başlar."}


def _ldconfig_names(runner=subprocess.run) -> set[str]:
    try:
        res = runner(["ldconfig", "-p"], capture_output=True, text=True, timeout=20, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return set()
    return {line.strip().split(" ", 1)[0] for line in res.stdout.splitlines()[1:] if line.strip()}


def _elf_needed(path: Path, runner=subprocess.run) -> list[str]:
    try:
        with path.open("rb") as fh:
            if fh.read(4) != b"\x7fELF":
                return []
        res = runner(["readelf", "-d", "--", str(path)], capture_output=True, text=True, timeout=20, check=False)
    except (OSError, subprocess.TimeoutExpired):
        return []
    return re.findall(r"\(NEEDED\)\s+Shared library: \[([^\]]+)\]", res.stdout)


def missing_libraries(dest: Path, exes: list[str], *, runner=subprocess.run) -> list[str]:
    """Shared libraries an installed binary needs that neither the system nor the package provides."""
    targets: list[Path] = []
    for raw in exes:
        p = Path(raw)
        if p.name == "AppRun" and p.parent.name == _APPIMAGE_ROOT:
            entry = embedded_desktop_entry(dest)
            prog = Path(entry.get("Exec_program", "")).name
            hit = next((c for c in p.parent.rglob(prog) if c.is_file()), None) if prog else None
            if hit is not None:
                targets.append(hit)
            continue
        targets.append(p)
    needed: list[str] = []
    for t in targets[:3]:
        for lib in _elf_needed(t, runner):
            if lib not in needed:
                needed.append(lib)
    if not needed:
        return []
    system = _ldconfig_names(runner)
    bundled = {p.name for p in dest.rglob("*.so*") if p.is_file()}
    return [lib for lib in needed if lib not in system and lib not in bundled]


def verify_release_signature(rel: dict[str, Any], asset: str, data: bytes, *, read: Reader = _fetch,
                             runner=subprocess.run) -> dict[str, str]:
    """Check a publisher signature next to the asset (or its checksum file) when the release has one.

    OpenPGP signatures are verified against the keys the release owner publishes on their GitHub account, in a
    throw-away keyring without network key retrieval. A bad signature blocks the install; a missing key or tool is
    reported honestly and the install relies on the verified SHA-256 digest.
    """
    names = {a["name"]: a for a in rel.get("assets") or []}
    row = names.get(asset) or {}
    signed_name, signed_bytes = asset, data
    sig_row = next((names[asset + sfx] for sfx in _SIGNATURE_SUFFIXES if asset + sfx in names), None)
    if sig_row is None and row.get("sha256_source"):
        src = row["sha256_source"]
        sig_row = next((names[src + sfx] for sfx in _SIGNATURE_SUFFIXES if src + sfx in names), None)
        if sig_row is not None:
            try:
                signed_name, signed_bytes = src, read(names[src]["download_url"], MAX_CHECKSUM_ASSET_BYTES)
            except Exception as exc:
                return {"status": "unverified", "detail": f"imzalı özet dosyası okunamadı: {exc}",
                        "note": "İmza dosyası var ama imzalı özet dosyası okunamadı."}
    if sig_row is None:
        return {"status": "none", "detail": "", "note": "Yayıncı bu dosya için imza yayımlamamış."}
    sig_name = sig_row["name"]
    if sig_name.casefold().endswith(".minisig"):
        return {"status": "unverified", "detail": "minisign",
                "note": f"minisign imzası ({sig_name}) var; sistemde minisign olmadığından doğrulanamadı."}
    gpg = shutil.which("gpg")
    if not gpg:
        return {"status": "unverified", "detail": "gpg yok", "note": f"İmza ({sig_name}) var; gpg bulunamadı."}
    owner = str(rel.get("repo") or "").split("/")[0]
    try:
        sig = read(sig_row["download_url"], 64 * 1024)
        keys = read(f"https://github.com/{quote(owner)}.gpg", 512 * 1024) if owner else b""
    except Exception as exc:
        return {"status": "unverified", "detail": str(exc)[:120], "note": f"İmza ({sig_name}) okunamadı."}
    if b"BEGIN PGP PUBLIC KEY BLOCK" not in keys:
        return {"status": "unverified", "detail": "anahtar yok",
                "note": f"İmza ({sig_name}) var; yayıncının GitHub hesabında OpenPGP anahtarı yok, doğrulanamadı."}
    with tempfile.TemporaryDirectory(prefix=".jarvis-gpg-") as gh:
        ghp = Path(gh)
        os.chmod(ghp, 0o700)
        (ghp / "keys.asc").write_bytes(keys)
        (ghp / "file").write_bytes(signed_bytes)
        (ghp / "file.sig").write_bytes(sig)
        base = [gpg, "--homedir", str(ghp), "--batch", "--no-tty", "--no-auto-key-retrieve",
                "--keyserver", "hkps://invalid.invalid"]
        try:
            runner(base + ["--import", str(ghp / "keys.asc")], capture_output=True, timeout=30, check=False)
            res = runner(base + ["--status-fd", "1", "--verify", str(ghp / "file.sig"), str(ghp / "file")],
                         capture_output=True, text=True, timeout=30, check=False)
        except (OSError, subprocess.TimeoutExpired) as exc:
            return {"status": "unverified", "detail": str(exc)[:120], "note": "İmza doğrulaması tamamlanamadı."}
    status = res.stdout or ""
    if "[GNUPG:] BADSIG" in status:
        return {"status": "bad", "detail": sig_name, "note": f"İmza ({sig_name}) GEÇERSİZ."}
    if "[GNUPG:] GOODSIG" in status or "[GNUPG:] VALIDSIG" in status:
        target = "dosyanın" if signed_name == asset else f"özet dosyasının ({signed_name})"
        return {"status": "good", "detail": sig_name,
                "note": f"Yayıncı OpenPGP imzası ({sig_name}) {target} için GitHub hesabındaki anahtarla doğrulandı."}
    return {"status": "unverified", "detail": "anahtar eşleşmedi",
            "note": f"İmza ({sig_name}) var; imzalayan anahtar yayıncının GitHub hesabındaki anahtarlar arasında değil."}


def _launcher_note(launcher: dict[str, Any]) -> str:
    if not launcher.get("launcher"):
        return ""
    if launcher.get("launcher_terminal"):
        return (f"Uygulama menüsüne '{launcher['launcher_name']}' başlatıcısı eklendi (komut satırı programı); "
                f"çıktı/sürüm doğrulaması için `packages_run_user_release` (çevrimdışı kum havuzu) veya "
                f"terminalde açmak için `desktop_launch_app` kullanabilirsin. ")
    return (f"Uygulama menüsüne '{launcher['launcher_name']}' başlatıcısı eklendi (grafik program); "
            f"çalıştırmak için `desktop_launch_app` ile '{launcher['launcher_name']}' aç ve süreci doğrula. ")


def find_user_release(query: str, home: Path | None = None) -> dict[str, Any] | None:
    q = re.sub(r"[^a-z0-9]+", "", query.casefold())
    if len(q) < 3:
        return None
    for data in list_user_releases(home):
        repo = str(data.get("repo") or "")
        names = {re.sub(r"[^a-z0-9]+", "", part.casefold()) for part in (repo, repo.split("/")[-1])}
        if any(q == n or (len(q) >= 5 and q in n) for n in names if n):
            data["executables"] = _executables(Path(data["path"]), repo)
            return data
    return None


def _resolve_installed_repo_base(root: Path, repo: str) -> Path:
    """Resolve an installed user-release directory strictly under `root`, matching repo casing."""
    direct = root / repo.replace("/", "-")
    if direct.is_dir() and not direct.is_symlink():
        return direct
    want_cf = repo.replace("/", "-").casefold()
    if root.is_dir():
        for child in root.iterdir():
            if not child.is_symlink() and child.is_dir() and child.name.casefold() == want_cf:
                return child
    return direct


def remove_user_release(repo: str, *, home: Path | None = None, trash=None) -> dict[str, Any]:
    """Move a Yaver user-space release (all tags) to the trash and drop its launcher. Reversible via trash."""
    repo = repo.strip()
    if not REPO_RE.fullmatch(repo):
        raise ExternalSourceError("Geçersiz depo adı (sahip/proje).")
    root = install_root(home)
    base = _resolve_installed_repo_base(root, repo)
    if base.is_symlink() or not base.is_dir() or base.resolve().parent != root.resolve():
        raise ExternalSourceError(f"{repo} Yaver kullanıcı alanı kurulumları arasında bulunamadı.")
    if not any(base.glob("*/.yaver-release.json")):
        raise ExternalSourceError("Klasör Yaver kurulum kaydı taşımıyor; güvenlik için kaldırılmadı.")
    running = _running_from(base)
    if running:
        raise ExternalSourceError(f"Program hâlâ çalışıyor (PID {', '.join(map(str, running[:5]))}); önce kapatılmalı.")
    mover = trash or _move_to_trash
    mover(base)
    launcher = _launcher_path(repo, home)
    if launcher.is_file():
        mover(launcher)
    gone = not base.exists() and not launcher.exists()
    return {"ok": gone, "verified": gone, "path": str(base), "reversible": True,
            "summary": (f"{repo} kullanıcı alanı kurulumu ve menü başlatıcısı çöpe taşındı; geri yüklenebilir."
                        if gone else f"{repo} tamamen kaldırılamadı.")}


def _version_shape(name: str) -> str:
    """Asset name with version numbers blanked, so the same artifact can be found in a newer release."""
    return re.sub(r"v?\d+(?:[._-]\d+)*", "#", name.casefold())


def matching_asset(old_asset: str, assets: list[dict[str, Any]]) -> str:
    shape = _version_shape(old_asset)
    hits = [a for a in assets if a["linux_score"] >= 0 and _version_shape(a["name"]) == shape]
    return hits[0]["name"] if len(hits) == 1 else ""


def repair_user_release_launcher(repo: str, *, home: Path | None = None) -> dict[str, Any]:
    """Rebuild the menu launcher of a release Yaver already installed: no download, no change to program files."""
    rows = installed_manifests(repo, home)
    if not rows:
        raise ExternalSourceError(f"{repo} için Yaver kullanıcı alanı kurulum kaydı bulunamadı; onarılacak başlatıcı yok.")
    current = rows[0]
    dest = Path(current["path"])
    canonical = str(current.get("repo") or repo)
    return _finish_install(canonical, dest, home=home,
                           extra={"tag": current.get("tag", dest.name), "repaired": True, "downloaded": False},
                           headline=f"{canonical} {current.get('tag', dest.name)} başlatıcısı ve menü kaydı indirme yapmadan yeniden oluşturuldu ({dest}).")


def installed_manifests(repo: str, home: Path | None = None) -> list[dict[str, Any]]:
    root = install_root(home)
    base = _resolve_installed_repo_base(root, repo)
    if base.is_symlink() or not base.is_dir() or base.resolve().parent != root.resolve():
        return []
    out = []
    for mf in base.glob("*/.yaver-release.json"):
        try:
            data = json.loads(mf.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        data["path"] = str(mf.parent)
        data["_mtime"] = mf.stat().st_mtime
        out.append(data)
    out.sort(key=lambda d: d["_mtime"], reverse=True)
    return out


def update_user_release(repo: str, *, read: Reader = _fetch, home: Path | None = None, cancel_event=None,
                        trash=None, check_only: bool = False) -> dict[str, Any]:
    """Update a Yaver user-space install the same way it was installed; old versions go to the trash."""
    repo = str(repo or "").strip()
    if not REPO_RE.fullmatch(repo):
        raise ExternalSourceError("Geçersiz depo adı (sahip/proje).")
    installs = installed_manifests(repo, home)
    if not installs:
        raise ExternalSourceError(f"{repo} Yaver kullanıcı alanı kurulumları arasında bulunamadı.")
    current = installs[0]
    method = str(current.get("method") or "release")
    if method == "source":
        from .source_build import latest_source_ref
        latest_tag = latest_source_ref(repo, read=read)["tag"]
    else:
        rel = github_latest_release(repo, read=read)
        latest_tag = rel["tag"]
    old_tag = str(current.get("tag") or "")
    if latest_tag == old_tag:
        return {"ok": True, "verified": True, "up_to_date": True, "tag": old_tag, "method": method,
                "summary": f"{repo} güncel: kurulu sürüm {old_tag}, yayımlanan en yeni sürüm de {latest_tag}."}
    if check_only:
        return {"ok": True, "verified": True, "up_to_date": False, "tag": old_tag, "latest_tag": latest_tag,
                "summary": f"{repo} için yeni sürüm var: {old_tag} → {latest_tag} (henüz kurulmadı)."}
    base = Path(current["path"]).parent
    running = _running_from(base)
    if running:
        raise ExternalSourceError(f"Program çalışıyor (PID {', '.join(map(str, running[:5]))}); güncellemeden önce kapatılmalı.")
    if method == "source":
        from .source_build import build_user_release_from_source
        result = build_user_release_from_source(repo, latest_tag, read=read, home=home, cancel_event=cancel_event,
                                                features=current.get("features") or None)
    else:
        asset = matching_asset(str(current.get("asset") or ""), rel["assets"]) or rel["recommended_asset"]
        result = install_user_release(repo, asset, read=read, home=home, cancel_event=cancel_event)
    new_path = Path(result["path"]).resolve()
    mover = trash or _move_to_trash
    retired = []
    for old in installs:
        old_path = Path(old["path"])
        if old_path.resolve() != new_path and old_path.is_dir():
            mover(old_path)
            retired.append(str(old.get("tag") or old_path.name))
    result = dict(result)
    result.update({"updated_from": old_tag, "updated_to": latest_tag, "retired_versions": retired})
    result["summary"] = (f"{repo} {old_tag} → {latest_tag} güncellendi; eski sürüm(ler) çöpe taşındı "
                         f"({', '.join(retired) or 'yok'}), geri yüklenebilir. " + result.get("summary", ""))
    return result


def _running_from(base: Path) -> list[int]:
    pids = []
    prefix = str(base.resolve()) + os.sep
    for proc in Path("/proc").iterdir():
        if not proc.name.isdigit():
            continue
        try:
            exe = os.readlink(proc / "exe")
        except OSError:
            continue
        if exe.startswith(prefix):
            pids.append(int(proc.name))
    return pids


def _move_to_trash(path: Path) -> None:
    gio = shutil.which("gio")
    if gio is None:
        raise ExternalSourceError("Çöp kutusu aracı (gio) bulunamadı; kalıcı silme yapılmadı.")
    result = subprocess.run([gio, "trash", "--", str(path)], capture_output=True, text=True, timeout=30, check=False)
    if result.returncode != 0:
        raise ExternalSourceError("Çöpe taşıma başarısız; hiçbir dosya kalıcı silinmedi.")


def list_user_releases(home: Path | None = None) -> list[dict[str, Any]]:
    root = install_root(home)
    out = []
    if not root.is_dir():
        return out
    for mf in sorted(root.glob("*/*/.yaver-release.json")):
        try:
            data = json.loads(mf.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        data["path"] = str(mf.parent)
        out.append(data)
    return out


def user_output_dir(value: str, *, home: Path | None = None) -> Path:
    """A visible, existing folder inside the user's home that a sandboxed program may write its output into.

    The home folder itself, hidden folders (keys, browser profiles, app data) and anything outside home are refused,
    so only the chosen folder (e.g. ~/Belgeler) becomes writable inside the otherwise read-only sandbox."""
    user_home = (home or Path.home()).resolve()
    raw = str(value or "").strip()
    if not raw or "\x00" in raw:
        raise ExternalSourceError("Çıktı klasörü belirtilmedi.")
    cand = Path(raw[2:] if raw.startswith("~/") else raw)
    cand = cand if cand.is_absolute() else user_home / cand
    try:
        resolved = cand.resolve(strict=True)
    except OSError:
        raise ExternalSourceError(f"Çıktı klasörü bulunamadı: {raw}") from None
    if not resolved.is_dir() or not resolved.is_relative_to(user_home) or resolved == user_home:
        raise ExternalSourceError("Çıktı klasörü ev dizininin içinde var olan bir alt klasör olmalı (ev dizininin kendisi olamaz).")
    if any(part.startswith(".") for part in resolved.relative_to(user_home).parts):
        raise ExternalSourceError("Gizli klasörler (anahtarlar, tarayıcı profilleri, uygulama verileri) çıktı klasörü olamaz.")
    if resolved.stat().st_uid != os.getuid():
        raise ExternalSourceError("Çıktı klasörü bu kullanıcıya ait değil.")
    return resolved


def run_user_release(
    repo: str,
    args: list[str] | tuple[str, ...] = (),
    *,
    executable: str = "",
    stdin_text: str = "",
    workspace_root: Path | None = None,
    home: Path | None = None,
    timeout_s: float = 10.0,
    cancel_event=None,
    output_dir: str = "",
) -> dict[str, Any]:
    """Run a verified Yaver-installed user-space release binary inside an offline Bubblewrap sandbox."""
    repo = str(repo or "").strip()
    if not REPO_RE.fullmatch(repo):
        raise ExternalSourceError("Geçersiz depo adı (sahip/proje).")
    root = install_root(home).resolve()
    base = _resolve_installed_repo_base(root, repo)
    if base.is_symlink() or not base.is_dir() or base.resolve().parent != root:
        raise ExternalSourceError(f"{repo} Yaver kullanıcı alanı kurulumları arasında bulunamadı.")
    manifests = sorted(base.glob("*/.yaver-release.json"), key=lambda p: p.stat().st_mtime, reverse=True)
    if not manifests:
        raise ExternalSourceError("Klasör Yaver kurulum kaydı taşımıyor; güvenlik için çalıştırılmadı.")
    dest = manifests[0].parent.resolve()
    if not str(dest).startswith(str(root) + os.sep):
        raise ExternalSourceError("Kurulum yolu güvenli kök dışına çıkıyor.")
    exes = _executables(dest, repo)
    if not exes:
        raise ExternalSourceError(f"{repo} kurulumunda çalıştırılabilir ikili bulunamadı.")
    chosen_exe = Path(exes[0])
    if executable.strip():
        want = Path(executable.strip()).name
        match = next((Path(p) for p in exes if Path(p).name == want), None)
        if match is None:
            raise ExternalSourceError(f"'{want}' bu kurulumun doğrulanmış yürütülebilirleri arasında yok.")
        chosen_exe = match
    chosen_resolved = chosen_exe.resolve()
    if not str(chosen_resolved).startswith(str(dest) + os.sep) or not os.access(chosen_resolved, os.X_OK):
        raise ExternalSourceError("Yürütülebilir dosya kurulum sınırları içinde değil.")

    clean_args: list[str] = []
    for raw_arg in list(args or ())[:24]:
        s = str(raw_arg)
        if "\x00" in s or len(s) > 400:
            raise ExternalSourceError("Geçersiz komut argümanı.")
        clean_args.append(s)
    bwrap = shutil.which("bwrap")
    if not bwrap:
        raise ExternalSourceError("Yalıtılmış çalıştırma için Bubblewrap (bwrap) bulunamadı.")
    ws_dir: Path | None = None
    out_target: Path | None = None
    if str(output_dir or "").strip():
        # The program writes into an empty staging folder; new files are moved into the chosen folder afterwards
        # without replacing anything there, so a sandboxed program can never overwrite or delete user files.
        out_target = user_output_dir(output_dir, home=home)
        ws_dir = Path(tempfile.mkdtemp(prefix=".jarvis-run-", dir=out_target))
    elif workspace_root is not None:
        ws_cand = Path(workspace_root).resolve()
        if ws_cand.is_dir():
            ws_dir = ws_cand
    argv = [
        bwrap,
        "--unshare-net",
        "--die-with-parent",
        "--new-session",
        "--ro-bind", "/", "/",
        "--dev", "/dev",
        "--proc", "/proc",
        "--tmpfs", "/tmp",
        "--ro-bind", str(dest), str(dest),
    ]
    if ws_dir is not None:
        argv.extend(["--bind", str(ws_dir), str(ws_dir), "--chdir", str(ws_dir)])
    else:
        argv.extend(["--chdir", "/tmp"])
    argv.extend(["--", str(chosen_resolved), *clean_args])
    capped_timeout = max(1.0, min(15.0, float(timeout_s or 10.0)))
    env = {"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8", "LC_ALL": "C.UTF-8", "HOME": "/tmp"}

    def _workspace_files() -> dict[str, tuple[int, int]]:
        if ws_dir is None:
            return {}
        out: dict[str, tuple[int, int]] = {}
        try:
            for entry in list(os.scandir(ws_dir))[:2000]:
                if entry.is_file(follow_symlinks=False):
                    st = entry.stat(follow_symlinks=False)
                    out[entry.name] = (st.st_size, st.st_mtime_ns)
        except OSError:
            return {}
        return out

    before_files = _workspace_files()
    started = time.monotonic()
    try:
        proc = subprocess.Popen(
            argv,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            env=env,
            text=True,
            encoding="utf-8",
            errors="replace",
        )
        try:
            out, err = proc.communicate(input=(stdin_text[:32768] if stdin_text else None), timeout=capped_timeout)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.communicate()
            if out_target is not None and ws_dir is not None:
                shutil.rmtree(ws_dir, ignore_errors=True)
            return {
                "ok": False,
                "verified": False,
                "repo": repo,
                "executable": str(chosen_resolved),
                "sandbox": "bubblewrap-offline",
                "error": f"Program {capped_timeout:.0f} sn içinde sonlanmadı.",
                "summary": f"{repo} yalıtılmış çevrimdışı denemede zaman aşımına uğradı.",
            }
    except OSError as exc:
        if out_target is not None and ws_dir is not None:
            shutil.rmtree(ws_dir, ignore_errors=True)
        raise ExternalSourceError(f"Yalıtılmış çalıştırma başlatılamadı: {exc}") from exc
    elapsed_ms = int((time.monotonic() - started) * 1000)
    produced = [{"path": str(ws_dir / name), "size": meta[0]} for name, meta in sorted(_workspace_files().items())
                if before_files.get(name) != meta][:20] if ws_dir is not None else []
    run_note = ""
    if out_target is not None and ws_dir is not None:
        moved = []
        for item in produced:
            src_file = Path(item["path"])
            final = out_target / src_file.name
            n = 2
            while final.exists() or final.is_symlink():
                final = out_target / f"{src_file.stem} ({n}){src_file.suffix}"
                n += 1
            try:
                os.rename(src_file, final)
                moved.append({"path": str(final), "size": item["size"]})
            except OSError:
                continue
        produced = moved
        shutil.rmtree(ws_dir, ignore_errors=True)
        ws_dir = out_target
    elif ws_dir is None and proc.returncode == 0 and any("/" in a or re.search(r"\.[A-Za-z0-9]{2,5}$", a)
                                                          for a in clean_args):
        run_note = (" Not: kum havuzu salt okunurdur; program bir dosya yazmaya çalıştıysa kaydedilmemiştir. "
                    "Çıktı dosyası için output_dir (ör. ~/Belgeler) ve göreli dosya adıyla yeniden çalıştır.")
    stdout_trim = (out or "")[:8192]
    stderr_trim = (err or "")[:4096]
    ok = proc.returncode == 0
    return {
        "ok": ok,
        "verified": True,
        "repo": repo,
        "executable": str(chosen_resolved),
        "args": clean_args,
        "exit_code": int(proc.returncode),
        "elapsed_ms": elapsed_ms,
        "sandbox": "bubblewrap-offline",
        "stdout": stdout_trim,
        "stderr": stderr_trim,
        "workspace": str(ws_dir) if ws_dir is not None else "",
        "produced_files": produced,
        "summary": (
            f"{repo} ({chosen_resolved.name}) çevrimdışı Bubblewrap kum havuzunda çalıştırıldı "
            f"(çıkış: {proc.returncode}, {elapsed_ms} ms)."
            + (" Çalışma klasöründe oluşan/değişen dosyalar: "
               + ", ".join(f"{d['path']} ({d['size']} bayt)" for d in produced[:6])
               + ("." if out_target is not None else " (kullanıcı klasörüne almak için files_export_to_user_folder).")
               if produced else (" Çıktı klasörüne yeni dosya yazılmadı." if out_target is not None else ""))
            + run_note
            + (f"\nÇıktı:\n{stdout_trim[:600]}" if stdout_trim.strip() else "")
            + (f"\nHata çıktısı:\n{stderr_trim[:400]}" if stderr_trim.strip() and not ok else "")
        ),
    }
