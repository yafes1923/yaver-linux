"""Intelligent Application Discovery, Secure Package Preview, and Post-Install Verification.

Security invariants:
- Reuses Yaver's existing package_worker / native_alpm / PackageService / #632 Polkit helper pipeline.
- NEVER installs packages silently, NEVER bypasses Polkit or Root approval, NEVER invokes yay/paru as root.
- Honestly distinguishes Official CachyOS/Arch repos, Flatpak, AUR (disabled by security policy without PKGBUILD review),
  and upstream releases.
- Stops cleanly at the authorization boundary when a real package installation is needed.
"""
from __future__ import annotations

import os
from pathlib import Path
import re
import shlex
import shutil
import subprocess
import threading
import time
from typing import Any

from ..security import PolicyError
from .contracts import CapabilitySpec, RiskLevel
from .registry import CapabilityRegistry
from .system_ops import PKG_NAME_RE, run_safe_argv


class PackageNotInOfficialRepos(PolicyError):
    """No official-repository candidate: callers should escalate to AI-assisted source discovery, not stop."""


def _source_build():
    from . import source_build
    return source_build


def _external_sources():
    from . import external_sources
    return external_sources

QUERY_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+\- ]{0,60}$")

# Standard FreeDesktop .desktop Categories & generic multilingual category aliases (zero hardcoded product lists).
_CATEGORY_ALIASES: dict[str, tuple[str, ...]] = {
    "browser": ("webbrowser", "browser", "tarayici", "tarayıcı"),
    "webbrowser": ("webbrowser", "browser", "tarayici", "tarayıcı"),
    "tarayici": ("webbrowser", "browser", "tarayici", "tarayıcı"),
    "tarayıcı": ("webbrowser", "browser", "tarayici", "tarayıcı"),
    "editor": ("texteditor", "development", "ide", "metin düzenleyici", "kod düzenleyici"),
    "office": ("office", "wordprocessor", "spreadsheet", "ofis"),
    "video": ("audiovideo", "video", "audio", "multimedya"),
    "audio": ("audiovideo", "audio", "ses"),
    "graphics": ("graphics", "2dgraphics", "3dgraphics", "grafik", "görsel"),
    "game": ("game", "oyun"),
    "development": ("development", "ide", "geliştirme"),
    "terminal": ("terminalemulator", "terminal", "konsol"),
    "network": ("network", "ağ"),
    "system": ("system", "sistem"),
    "utility": ("utility", "araç"),
}


def parse_arch_version(raw: str) -> dict[str, str]:
    """Normalize Arch/CachyOS `[epoch:]pkgver[-pkgrel]` version without losing raw metadata."""
    text = str(raw or "").strip()
    if not text:
        return {"raw": "", "epoch": "", "upstream_version": "", "package_release": "", "display": ""}
    epoch = ""
    rest = text
    if ":" in rest:
        cand_epoch, cand_rest = rest.split(":", 1)
        if cand_epoch.isdigit():
            epoch = cand_epoch
            rest = cand_rest
    pkgrel = ""
    upstream = rest
    if "-" in rest:
        head, tail = rest.rsplit("-", 1)
        if head and re.fullmatch(r"[0-9][0-9A-Za-z._]*", tail):
            upstream = head
            pkgrel = tail
    meta = f" (paket: {text})" if (epoch or pkgrel) else ""
    return {
        "raw": text,
        "epoch": epoch,
        "upstream_version": upstream,
        "package_release": pkgrel,
        "display": f"{upstream}{meta}",
    }


_REPO_PRIORITY: dict[str, int] = {
    "cachyos-extra-znver4": 0,
    "cachyos-znver4": 1,
    "cachyos-v4": 2,
    "cachyos-extra-v4": 2,
    "cachyos-extra-v3": 3,
    "cachyos-v3": 4,
    "cachyos": 5,
    "extra": 6,
    "core": 7,
    "multilib": 8,
}

_LOW_PRIORITY_PREFIXES = ("python-", "python2-", "lib", "perl-", "ruby-", "haskell-", "lua-", "mingw-", "r-", "qt5-", "qt6-")
_LOW_PRIORITY_SUFFIXES = (
    "-common", "-data", "-docs", "-doc", "-dev", "-devel", "-headers", "-debug",
    "-core", "-api", "-api-core", "-local-agent", "-daemon", "-service", "-libs", "-lib", "-plugin", "-plugins",
)
_USER_APP_SUFFIXES = ("-gtk-app", "-qt-app", "-app", "-gui", "-desktop", "-client")


_DEBIAN_QUERY_RE = re.compile(r"^(?!-)[0-9A-Za-zÇĞİÖŞÜçğıöşü._+\- ]{1,60}$")


def _package_family() -> tuple[str, str]:
    """Return ('arch'|'debian'|'', pretty_name).

    Uses pacman whenever /usr/bin/pacman exists or distro family is 'arch' so existing
    Arch-mocked tests keep working on Debian hosts; uses apt only on Debian without pacman;
    otherwise preserves legacy pacman behavior without raising new PolicyErrors.
    """
    from ..setup_info import distro
    family, pretty_name = distro()
    if Path("/usr/bin/pacman").is_file() or family == "arch":
        return "arch", pretty_name
    if family == "debian":
        return "debian", pretty_name
    return "", pretty_name


def _parse_appstream_output(output: str) -> list[dict[str, Any]]:
    """Parse `appstreamcli search` component blocks (supports both LC_ALL=C and LANG=tr labels)."""
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    blocks = re.split(r"\n\s*---\s*\n|\n{2,}", output or "")
    for block in blocks:
        pkg = ""
        name = ""
        summary = ""
        for line in block.splitlines():
            key, sep, val = line.partition(":")
            if not sep:
                continue
            k = key.strip().casefold()
            v = val.strip()
            if not v:
                continue
            if k in ("package", "paket") and not pkg:
                pkg = v.split()[0]
            elif k in ("name", "ad") and not name:
                name = v
            elif k in ("summary", "özet", "ozet") and not summary:
                summary = v
        if pkg and pkg not in seen and PKG_NAME_RE.fullmatch(pkg):
            seen.add(pkg)
            desc = f"{name}: {summary}" if (name and summary) else (summary or name)
            rows.append({
                "repo": "apt",
                "package": pkg,
                "version": "",
                "installed": False,
                "description": desc[:180],
                "source": "appstream",
            })
            if len(rows) >= 20:
                break
    return rows


APT_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9+.-]{1,99}$")
_APP_FILLER_WORDS = frozenset({
    "program", "programı", "programi", "programını", "uygulama", "uygulaması", "uygulamasi", "uygulamasını", "bir", "şu", "bana",
})


def _distro_family() -> tuple[str, str]:
    return _package_family()


def _parse_apt_search_output(output: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    for line in output.splitlines():
        if len(rows) >= 120:
            break
        pkg, sep, desc = line.partition(" - ")
        pkg = pkg.strip()
        if sep and pkg and PKG_NAME_RE.fullmatch(pkg):
            rows.append({
                "repo": "apt",
                "package": pkg,
                "version": "",
                "installed": False,
                "description": desc.strip()[:180],
            })
    return rows


def _dpkg_installed_version(package: str, *, cancel_event=None) -> str:
    res = run_safe_argv(
        ["/usr/bin/dpkg-query", "-W", "-f=${Status}\t${Version}\n", "--", package],
        timeout_s=4.0,
        cancel_event=cancel_event,
    )
    if res["exit_code"] == 0 and res["output"].strip():
        line = res["output"].splitlines()[0].strip()
        status, sep, ver = line.partition("\t")
        if sep and status.strip().lower().startswith("install ok installed"):
            return ver.strip()
    return ""


def _apt_cache_policy(package: str, *, cancel_event=None) -> tuple[str, str]:
    res = run_safe_argv(["/usr/bin/apt-cache", "policy", "--", package], timeout_s=5.0, cancel_event=cancel_event)
    if res["exit_code"] != 0 or not res["output"].strip():
        return "", ""
    installed_ver = ""
    candidate_ver = ""
    for line in res["output"].splitlines():
        stripped = line.strip()
        if stripped.startswith("Installed:"):
            val = stripped.split(":", 1)[1].strip()
            installed_ver = "" if val in ("", "(none)") else val
        elif stripped.startswith("Candidate:"):
            val = stripped.split(":", 1)[1].strip()
            candidate_ver = "" if val in ("", "(none)") else val
    return installed_ver, candidate_ver


def _apt_cache_show_fields(package: str, *, cancel_event=None) -> dict[str, str]:
    res = run_safe_argv(["/usr/bin/apt-cache", "show", "--", package], timeout_s=6.0, cancel_event=cancel_event)
    if res["exit_code"] != 0 or not res["output"].strip():
        return {}
    fields: dict[str, str] = {}
    for line in res["output"].splitlines():
        if not line.strip():
            break
        if ":" in line and not line[0].isspace():
            k, v = line.split(":", 1)
            fields[k.strip().lower()] = v.strip()
    return fields


def _apt_cache_rdepends(package: str, *, cancel_event=None) -> list[str]:
    res = run_safe_argv(
        [
            "/usr/bin/apt-cache", "rdepends", "--installed",
            "--no-recommends", "--no-suggests", "--no-conflicts",
            "--no-breaks", "--no-replaces", "--no-enhances",
            "--", package,
        ],
        timeout_s=5.0,
        cancel_event=cancel_event,
    )
    if res["exit_code"] != 0 or not res["output"].strip():
        return []
    deps: list[str] = []
    for line in res["output"].splitlines()[1:]:
        name = line.strip().lstrip("|").strip()
        if name and name != package and not name.lower().startswith("reverse depends") and name not in deps:
            deps.append(name)
            if len(deps) >= 12:
                break
    return deps


def _distro_metadata() -> dict[str, str]:
    import platform
    try:
        rel = platform.freedesktop_os_release()
        return {
            "id": str(rel.get("ID") or "linux").strip(),
            "id_like": str(rel.get("ID_LIKE") or "").strip(),
            "pretty_name": str(rel.get("PRETTY_NAME") or rel.get("NAME") or "Linux").strip(),
        }
    except OSError:
        return {"id": "linux", "id_like": "", "pretty_name": "Linux"}


def _parse_pacman_search_output(output: str) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    lines = output.splitlines()
    i = 0
    while i < len(lines) and len(rows) < 120:
        header = lines[i]
        if not header.startswith((" ", "\t")) and "/" in header:
            repo_pkg, _, rest = header.partition(" ")
            repo, _, pkg = repo_pkg.partition("/")
            ver = rest.split()[0] if rest.split() else ""
            inst = "[installed" in header.lower()
            desc = lines[i + 1].strip() if i + 1 < len(lines) and lines[i + 1].startswith((" ", "\t")) else ""
            rows.append({
                "repo": repo.strip(),
                "package": pkg.strip(),
                "version": ver.strip(),
                "installed": inst,
                "description": desc[:180],
            })
            i += 2
        else:
            i += 1
    return rows


def _clean_natural_package_query(raw: str) -> str:
    text = str(raw or "").strip().replace("’", "'")
    text = re.sub(
        r"(?i)\s+(?:paketini|programını|uygulamasını|yazılımını|paketi|programı|uygulaması|yazılımı)$",
        "",
        text,
    ).strip()
    text = re.sub(r"(?i)'(?:i|ı|u|ü|yi|yı|yu|yü|ni|nı|nu|nü)$", "", text).strip()
    return " ".join(text.split())


def _score_package_candidate(cand: dict[str, Any], tokens: list[str], raw_clean: str) -> tuple[int, str]:
    """Score a verified repository package against a natural-language query using metadata only."""
    pkg = cand["package"].casefold()
    desc = cand.get("description", "").casefold()
    repo = cand.get("repo", "").casefold()
    joined = "".join(tokens)
    hyphen = "-".join(tokens)
    wants_cli = any(t in ("cli", "terminal", "console", "komut", "tui") for t in tokens)
    wants_daemon = any(t in ("daemon", "servis", "service", "server", "sunucu", "agent") for t in tokens)
    wants_lib = any(t in ("python", "lib", "library", "sdk", "kutuphane", "kütüphane", "api", "core") for t in tokens)

    score = 0
    reason = "depo eşleşmesi"
    if pkg == raw_clean.casefold() or pkg == hyphen or pkg == joined:
        score += 120
        reason = "tam paket adı eşleşmesi"
    elif all(t in pkg for t in tokens):
        score += 75
        reason = "tüm terimler paket adında eşleşti"
    elif tokens and pkg.startswith(tokens[0]):
        score += 45
        reason = "paket adı öneki eşleşti"
    else:
        matched_in_pkg = sum(1 for t in tokens if t in pkg)
        matched_in_desc = sum(1 for t in tokens if t in desc)
        score += matched_in_pkg * 20 + matched_in_desc * 10
        if matched_in_pkg == 0 and matched_in_desc < len(tokens):
            score -= 35

    # Prefer user-facing desktop/GUI apps over helper libraries/daemons/CLI unless explicitly asked
    if not wants_lib and any(pkg.startswith(pref) for pref in _LOW_PRIORITY_PREFIXES):
        score -= 55
    if not wants_lib and not wants_daemon and any(pkg.endswith(suf) for suf in _LOW_PRIORITY_SUFFIXES):
        score -= 45
    if pkg.endswith("-cli") or "command line" in desc or "cli" in pkg.split("-"):
        score += 28 if wants_cli else -15
    if any(pkg.endswith(suf) for suf in _USER_APP_SUFFIXES):
        score += 26
        if reason == "tüm terimler paket adında eşleşti":
            reason = "resmî masaüstü uygulaması"
    if any(w in desc for w in ("gtk", "qt", "gui", "desktop", "graphical", "official app", "client")):
        score += 14
    if any(w in desc for w in ("library", "bindings", "headers", "development files", "internal")) and not wants_lib:
        score -= 30

    # Slight preference for CachyOS-optimized/official repos
    prio = _REPO_PRIORITY.get(repo, 20)
    score += max(0, 10 - prio)
    return score, reason


class AppInstallService:
    """Discovers trusted install sources, prepares real package previews, and verifies installed apps."""

    def __init__(self, *, desktop_service=None, package_service=None, gui_invoke=None, controlled_verifier=None, admin_service=None) -> None:
        self.desktop_service = desktop_service
        self.package_service = package_service
        self.gui_invoke = gui_invoke
        # Optional disposable test verifier (strictly for isolated unattended testing; never used on host pacman!)
        self.controlled_verifier = controlled_verifier
        self.admin_service = admin_service

    def resolve_package_candidates(self, query: str, *, cancel_event=None) -> dict[str, Any]:
        """Resolve natural-language application names into verified compatible distribution packages."""
        raw = _clean_natural_package_query(query)
        family, pretty_name = _package_family()
        query_ok = bool(_DEBIAN_QUERY_RE.fullmatch(raw)) if family == "debian" else bool(QUERY_RE.fullmatch(raw))
        if not raw or not query_ok or raw.startswith("-"):
            raise PolicyError("Geçersiz uygulama/paket sorgusu.")
        distro = _distro_metadata()
        tokens = [t for t in re.split(r"[\s/_]+", raw.casefold()) if t and not t.startswith("-")]
        if not tokens:
            raise PolicyError("Geçersiz uygulama/paket sorgusu.")

        hyphen = "-".join(tokens)
        joined = "".join(tokens)
        direct_candidates = list(dict.fromkeys([c for c in (raw.casefold(), hyphen, joined) if PKG_NAME_RE.fullmatch(c)]))

        if family == "debian":
            return self._resolve_debian_candidates(
                raw, tokens, direct_candidates, pretty_name, cancel_event=cancel_event
            )

        # 1. Check installed exact/direct packages
        installed_pkg = ""
        installed_version = ""
        for cand in direct_candidates:
            qres = run_safe_argv(["/usr/bin/pacman", "-Q", "--", cand], timeout_s=4.0, cancel_event=cancel_event)
            if qres["exit_code"] == 0 and qres["output"].strip():
                parts = qres["output"].strip().split(None, 1)
                if len(parts) == 2 and parts[0] == cand:
                    installed_pkg, installed_version = parts[0], parts[1]
                    break

        # 2. Query official distribution repositories using multi-token search (no premature 12-line cutoff)
        raw_matches: list[dict[str, Any]] = []
        search_queries: list[list[str]] = []
        if len(tokens) > 1:
            search_queries.append(tokens)
            search_queries.append([hyphen])
            if joined != hyphen:
                search_queries.append([joined])
        else:
            search_queries.append([tokens[0]])

        for q_args in search_queries:
            if cancel_event and cancel_event.is_set():
                break
            sres = run_safe_argv(["/usr/bin/pacman", "-Ss", "--", *q_args], timeout_s=6.0, cancel_event=cancel_event)
            if sres["exit_code"] == 0 and sres["output"].strip():
                raw_matches.extend(_parse_pacman_search_output(sres["output"]))
                if raw_matches and len(q_args) == len(tokens):
                    break

        # Fallback to first significant token if multi-token search returned zero matches
        if not raw_matches and len(tokens) > 1 and not (cancel_event and cancel_event.is_set()):
            longest = max(tokens, key=len)
            sres = run_safe_argv(["/usr/bin/pacman", "-Ss", "--", longest], timeout_s=6.0, cancel_event=cancel_event)
            if sres["exit_code"] == 0 and sres["output"].strip():
                raw_matches.extend(_parse_pacman_search_output(sres["output"]))

        # Deduplicate same package across repos (preferring highest-priority distro repo)
        dedup: dict[str, dict[str, Any]] = {}
        for row in raw_matches:
            pkg = row["package"]
            if not PKG_NAME_RE.fullmatch(pkg):
                continue
            prev = dedup.get(pkg)
            if prev is None or _REPO_PRIORITY.get(row["repo"], 99) < _REPO_PRIORITY.get(prev["repo"], 99):
                dedup[pkg] = dict(row)

        ranked: list[dict[str, Any]] = []
        for row in dedup.values():
            score, reason = _score_package_candidate(row, tokens, raw)
            row["score"] = score
            row["reason"] = reason
            row["exact"] = row["package"].casefold() in direct_candidates
            ranked.append(row)

        ranked.sort(key=lambda m: (-m["score"], _REPO_PRIORITY.get(m["repo"], 99), len(m["package"]), m["package"]))

        # If not installed under exact direct name, check if the top resolved candidate is already installed
        if not installed_pkg and ranked and ranked[0].get("installed"):
            installed_pkg = ranked[0]["package"]
            installed_version = ranked[0].get("version", "")

        recommended = ranked[0] if ranked and ranked[0]["score"] >= 35 else None
        ambiguous = False
        if len(ranked) >= 2 and recommended is not None:
            top, second = ranked[0], ranked[1]
            # Ambiguous only when top is NOT exact, both have high scores, and gap is very small
            if not top["exact"] and (top["score"] - second["score"]) < 10 and second["score"] >= 50:
                ambiguous = True

        # 3. Optional read-only Flatpak search
        flatpak_installed = Path("/usr/bin/flatpak").is_file()
        flatpak_matches: list[str] = []
        if flatpak_installed and not (cancel_event and cancel_event.is_set()):
            try:
                fres = run_safe_argv(
                    ["/usr/bin/flatpak", "search", "--columns=application,name,version", raw],
                    timeout_s=5.0,
                    cancel_event=cancel_event,
                )
                if fres["exit_code"] == 0:
                    for ln in fres["output"].splitlines()[:5]:
                        if "\t" in ln and "." in ln.split("\t")[0]:
                            flatpak_matches.append(ln.strip())
            except Exception:
                pass

        return {
            "ok": True,
            "query": raw,
            "tokens": tokens,
            "distro": distro,
            "package_manager": "pacman",
            "already_installed": bool(installed_pkg),
            "installed_package": installed_pkg,
            "installed_version": installed_version,
            "recommended": recommended,
            "ambiguous": ambiguous,
            "candidates": ranked[:8],
            "flatpak_installed": flatpak_installed,
            "flatpak_matches": flatpak_matches,
        }

    def _resolve_debian_candidates(
        self,
        raw: str,
        tokens: list[str],
        direct_candidates: list[str],
        pretty_name: str,
        *,
        cancel_event=None,
    ) -> dict[str, Any]:
        installed_pkg = ""
        installed_version = ""
        for cand in direct_candidates:
            ver = _dpkg_installed_version(cand, cancel_event=cancel_event)
            if ver:
                installed_pkg, installed_version = cand, ver
                break

        def stopped() -> bool:
            return bool(cancel_event and cancel_event.is_set())

        # 1) Exact package name. 2) AppStream: real applications, Turkish names, own relevance order.
        # 3) apt-cache substring search, only as a last resort.
        raw_matches: list[dict[str, Any]] = []
        from_appstream = False
        exact_name = installed_pkg
        for cand in direct_candidates:
            if exact_name or stopped():
                break
            if APT_NAME_RE.fullmatch(cand) and any(_apt_cache_policy(cand, cancel_event=cancel_event)):
                exact_name = cand
        if not exact_name and not stopped() and Path("/usr/bin/appstreamcli").is_file():
            short = " ".join(t for t in raw.split() if t.casefold() not in _APP_FILLER_WORDS)
            for phrase in dict.fromkeys(q for q in (short, raw) if q):
                # The first query after a metadata refresh builds the language cache (about 6 s measured).
                ares = run_safe_argv(["/usr/bin/appstreamcli", "search", "--", phrase], timeout_s=15.0,
                                     cancel_event=cancel_event, language="tr")
                if ares["exit_code"] == 0:
                    raw_matches = _parse_appstream_output(ares["output"])
                if raw_matches or stopped():
                    break
            from_appstream = bool(raw_matches)

        if not raw_matches and not stopped():
            queries = [[exact_name]] if exact_name else [tokens]
            if not exact_name and len(tokens) > 1:
                queries += [["-".join(tokens)], ["".join(tokens)]]
            for q_args in queries:
                if stopped():
                    break
                sres = run_safe_argv(["/usr/bin/apt-cache", "search", "--", *q_args], timeout_s=6.0, cancel_event=cancel_event)
                if sres["exit_code"] == 0:
                    raw_matches = _parse_apt_search_output(sres["output"])
                if raw_matches:
                    break
        if exact_name and not any(row["package"] == exact_name for row in raw_matches):
            fields = _apt_cache_show_fields(exact_name, cancel_event=cancel_event)
            raw_matches.insert(0, {
                "repo": "apt", "package": exact_name, "version": installed_version, "installed": bool(installed_pkg),
                "description": (fields.get("description-en") or fields.get("description") or "")[:180],
            })

        dedup: dict[str, dict[str, Any]] = {}
        for row in raw_matches:
            pkg = row["package"]
            if pkg not in dedup:
                dedup[pkg] = dict(row)

        ranked: list[dict[str, Any]] = []
        for row in dedup.values():
            score, reason = _score_package_candidate(row, tokens, raw)
            row["score"] = score
            row["reason"] = "AppStream eşleşmesi" if from_appstream else reason
            row["exact"] = row["package"].casefold() in direct_candidates
            ranked.append(row)

        if not from_appstream:  # AppStream already returns its own relevance order
            ranked.sort(key=lambda m: (-m["score"], len(m["package"]), m["package"]))
        top_limit = 5 if from_appstream else 8
        top_candidates = ranked[:top_limit]
        for row in top_candidates:
            inst_ver = _dpkg_installed_version(row["package"], cancel_event=cancel_event)
            if inst_ver:
                row["installed"] = True
                row["version"] = inst_ver
            elif not row["version"]:
                _iv, cand_ver = _apt_cache_policy(row["package"], cancel_event=cancel_event)
                if cand_ver:
                    row["version"] = cand_ver

        if not installed_pkg and top_candidates and top_candidates[0].get("installed") and not (from_appstream and len(top_candidates) > 1):
            installed_pkg = top_candidates[0]["package"]
            installed_version = top_candidates[0].get("version", "")

        if from_appstream and len(top_candidates) > 1:
            recommended = None
            ambiguous = True
        else:
            recommended = top_candidates[0] if top_candidates and (from_appstream or top_candidates[0]["score"] >= 35) else None
            ambiguous = False
            if len(top_candidates) >= 2 and recommended is not None:
                top, second = top_candidates[0], top_candidates[1]
                if not top["exact"] and (top["score"] - second["score"]) < 10 and second["score"] >= 50:
                    ambiguous = True
            # A substring hit, or a lone hit whose name does not match, is a guess: never a silent choice.
            if recommended is not None and not recommended["exact"]:
                title = f'{recommended["package"]} {recommended.get("description", "").partition(":")[0]}'.casefold()
                named = recommended["package"] in tokens or (from_appstream and any(t in title for t in tokens))
                if not named:
                    recommended, ambiguous = None, True

        flatpak_installed = Path("/usr/bin/flatpak").is_file()
        flatpak_matches: list[str] = []
        if flatpak_installed and not (cancel_event and cancel_event.is_set()):
            try:
                fres = run_safe_argv(
                    ["/usr/bin/flatpak", "search", "--columns=application,name,version", raw],
                    timeout_s=5.0,
                    cancel_event=cancel_event,
                )
                if fres["exit_code"] == 0:
                    for ln in fres["output"].splitlines()[:5]:
                        if "\t" in ln and "." in ln.split("\t")[0]:
                            flatpak_matches.append(ln.strip())
            except Exception:
                pass

        return {
            "ok": True,
            "query": raw,
            "tokens": tokens,
            "distro": {"id": "debian", "id_like": "", "pretty_name": pretty_name},
            "package_manager": "apt",
            "already_installed": bool(installed_pkg),
            "installed_package": installed_pkg,
            "installed_version": installed_version,
            "recommended": recommended,
            "ambiguous": ambiguous,
            "candidates": top_candidates,
            "flatpak_installed": flatpak_installed,
            "flatpak_matches": flatpak_matches,
        }

    def discover_sources(self, query: str, *, cancel_event=None) -> dict[str, Any]:
        """Check whether an app is installed and discover trusted official repo / Flatpak / AUR options."""
        family, pretty_name = _package_family()
        if family == "debian":
            resolved_info = self.resolve_package_candidates(query, cancel_event=cancel_event)
            raw = resolved_info["query"]
            tokens = resolved_info["tokens"]
            token = resolved_info["installed_package"] or (resolved_info["recommended"]["package"] if resolved_info["recommended"] else "-".join(tokens))
            installed_pkg_version = resolved_info["installed_version"]
            binary_path = shutil.which(token) or (shutil.which(tokens[0]) if len(tokens) == 1 else "") or ""
            desktop_match = ""
            if self.desktop_service is not None:
                try:
                    resolved = self.desktop_service.resolve_app(raw)
                    if resolved:
                        desktop_match = f"{resolved.get('name', '')} ({resolved.get('desktop_id', '')})"
                except Exception:
                    pass
            already_installed = bool(installed_pkg_version or binary_path or desktop_match)
            official_matches = resolved_info["candidates"]
            flatpak_installed = resolved_info["flatpak_installed"]
            flatpak_matches = resolved_info["flatpak_matches"]
            top_rec = resolved_info["recommended"]
            if already_installed:
                recommended = "already_installed"
            elif top_rec:
                recommended = f"official_apt:{top_rec['package']}"
            elif flatpak_matches:
                recommended = f"flatpak:{flatpak_matches[0].split()[0]}"
            else:
                recommended = "not_in_official_repos"

            summary_lines = [f"Uygulama/paket kaynak incelemesi: '{raw}' ({pretty_name} · apt)"]
            if already_installed:
                summary_lines.append(
                    "• Kurulu durumu: ZATEN KURULU"
                    + (f" (apt: {token} {installed_pkg_version})" if installed_pkg_version else "")
                    + (f" · İkili: {binary_path}" if binary_path else "")
                    + (f" · Masaüstü: {desktop_match}" if desktop_match else "")
                )
            else:
                summary_lines.append("• Kurulu durumu: Sistemde kurulu değil.")
            if official_matches:
                summary_lines.append(f"• Resmî {pretty_name} depoları ({len(official_matches)} uyumlu aday):")
                for m in official_matches[:5]:
                    tag = " [kurulu]" if m["installed"] else ""
                    rec_tag = " [önerilen]" if top_rec and m["package"] == top_rec["package"] else ""
                    ver_txt = f" ({m['version']})" if m.get("version") else ""
                    summary_lines.append(f"  - apt/{m['package']}{ver_txt}{tag}{rec_tag}: {m['description']}")
            else:
                summary_lines.append(f"• Resmî {pretty_name} depolarında doğrudan eşleşme bulunamadı.")
            if flatpak_installed:
                summary_lines.append(f"• Flatpak: {', '.join(flatpak_matches[:3]) if flatpak_matches else 'Eşleşme yok.'}")
            else:
                summary_lines.append("• Flatpak: Sistemde kurulu değil.")
            return {
                "ok": True,
                "verified": True,
                "query": raw,
                "distro": pretty_name,
                "already_installed": already_installed,
                "installed_package": resolved_info["installed_package"],
                "installed_version": installed_pkg_version,
                "binary_path": binary_path,
                "desktop_match": desktop_match,
                "official_matches": official_matches[:8],
                "recommended_package": top_rec["package"] if top_rec else "",
                "ambiguous": resolved_info["ambiguous"],
                "flatpak_installed": flatpak_installed,
                "flatpak_matches": flatpak_matches,
                "recommended_source": recommended,
                "summary": "\n".join(summary_lines),
            }
        from ..actions.native_alpm import YAVER_HELPER_PACKAGE, YAVER_HELPER_REPO, PackageError, check_helper_repository
        if _clean_natural_package_query(query).casefold() == YAVER_HELPER_PACKAGE:
            try:
                check_helper_repository()
                info = run_safe_argv(["/usr/bin/pacman", "-Si", "--", f"{YAVER_HELPER_REPO}/{YAVER_HELPER_PACKAGE}"],
                                     timeout_s=3.0, cancel_event=cancel_event)
                if info["exit_code"] != 0:
                    raise PackageError("İmzalı yaver-local deposunun eşitlenmiş veritabanında yardımcı paket bulunamadı.")
            except (OSError, PackageError, PolicyError) as exc:
                return {"ok": False, "verified": True, "package": YAVER_HELPER_PACKAGE, "summary": str(exc)}
            return {"ok": True, "verified": True, "package": YAVER_HELPER_PACKAGE, "repo": YAVER_HELPER_REPO,
                    "summary": "Yaver yardımcı paketi imzalı yerel depo yapılandırmasında bulundu."}
        resolved_info = self.resolve_package_candidates(query, cancel_event=cancel_event)
        raw = resolved_info["query"]
        tokens = resolved_info["tokens"]
        token = resolved_info["installed_package"] or (resolved_info["recommended"]["package"] if resolved_info["recommended"] else "-".join(tokens))

        installed_pkg_version = resolved_info["installed_version"]
        binary_path = shutil.which(token) or (shutil.which(tokens[0]) if len(tokens) == 1 else "") or ""
        desktop_match = ""
        if self.desktop_service is not None:
            try:
                resolved = self.desktop_service.resolve_app(raw)
                if resolved:
                    desktop_match = f"{resolved.get('name', '')} ({resolved.get('desktop_id', '')})"
            except Exception:
                pass

        already_installed = bool(installed_pkg_version or binary_path or desktop_match)
        official_matches = resolved_info["candidates"]
        flatpak_installed = resolved_info["flatpak_installed"]
        flatpak_matches = resolved_info["flatpak_matches"]
        top_rec = resolved_info["recommended"]
        distro_name = resolved_info["distro"]["pretty_name"]

        recommended = ""
        if already_installed:
            recommended = "already_installed"
        elif top_rec:
            recommended = f"official_pacman:{top_rec['repo']}/{top_rec['package']}"
        elif flatpak_matches:
            recommended = f"flatpak:{flatpak_matches[0].split()[0]}"
        else:
            recommended = "not_in_official_repos"

        summary_lines = [f"Uygulama/paket kaynak incelemesi: '{raw}' ({distro_name} · pacman)"]
        if already_installed:
            summary_lines.append(
                f"• Kurulu durumu: ZATEN KURULU"
                + (f" (pacman: {token} {installed_pkg_version})" if installed_pkg_version else "")
                + (f" · İkili: {binary_path}" if binary_path else "")
                + (f" · Masaüstü: {desktop_match}" if desktop_match else "")
            )
        else:
            summary_lines.append("• Kurulu durumu: Sistemde kurulu değil.")
        if official_matches:
            summary_lines.append(f"• Resmî {distro_name} / Arch depoları ({len(official_matches)} uyumlu aday):")
            for m in official_matches[:5]:
                tag = " [kurulu]" if m["installed"] else ""
                rec_tag = " [önerilen]" if top_rec and m["package"] == top_rec["package"] else ""
                summary_lines.append(f"  - {m['repo']}/{m['package']} ({m['version']}){tag}{rec_tag}: {m['description']}")
        else:
            summary_lines.append("• Resmî CachyOS/Arch depolarında doğrudan eşleşme bulunamadı. AUR ve resmî üst akış sürümü için "
                                 "packages_discover_external_sources kullan (kısaltmaysa önce tam program adını bağlamdan çıkar).")
        if flatpak_installed:
            summary_lines.append(f"• Flatpak: {', '.join(flatpak_matches[:3]) if flatpak_matches else 'Eşleşme yok.'}")
        else:
            summary_lines.append("• Flatpak: Sistemde kurulu değil.")
        summary_lines.append(
            "• AUR / Üst akış: Güvenlik politikası gereği AUR otomatik derlenmez ve imzasız uzak kurulum betikleri çalıştırılmaz. "
            "Resmî GitHub sürümü için `packages_discover_external_sources`, kullanıcı alanı SHA-256 kurulumu için "
            "`packages_install_user_release`, çevrimdışı kum havuzunda çalıştırma/doğrulama için `packages_run_user_release` "
            "hazır dosya yoksa kaynaktan kum havuzunda derleme için `packages_build_user_release_from_source`, güncelleme için "
            "`packages_update_user_release` ve Çöp'e taşıyarak kaldırma için `packages_remove_user_release` araçlarını kullanabilirsin."
        )

        return {
            "ok": True,
            "verified": True,
            "query": raw,
            "distro": distro_name,
            "already_installed": already_installed,
            "installed_package": resolved_info["installed_package"],
            "installed_version": installed_pkg_version,
            "binary_path": binary_path,
            "desktop_match": desktop_match,
            "official_matches": official_matches[:8],
            "recommended_package": top_rec["package"] if top_rec else "",
            "ambiguous": resolved_info["ambiguous"],
            "flatpak_installed": flatpak_installed,
            "flatpak_matches": flatpak_matches,
            "recommended_source": recommended,
            "summary": "\n".join(summary_lines),
        }

    def _package_request_context(
        self,
        *,
        capability: str,
        package: str,
        resolved_from: str = "",
        user_query: str = "",
        tainted: bool = False,
        exact_match: bool | None = None,
    ) -> dict[str, Any]:
        """Compute honest request context from the real user turn text — never from mode==Root."""
        from .authorization import derive_request_source
        from .contracts import TrustBoundary

        q = str(user_query or "").strip()
        if not q:
            return {
                "user_initiated": False,
                "exact_match": False,
                "source": "tainted" if tainted else "unknown",
                "tainted": bool(tainted),
            }
        is_exact = (
            bool(exact_match)
            if exact_match is not None
            else (not resolved_from or resolved_from.casefold() == str(package or "").casefold())
        )
        src = derive_request_source(
            explicit_source="tainted" if tainted else "",
            origin=TrustBoundary.USER,
            tainted=bool(tainted),
            user_query=q,
            capability=capability,
            params={
                "package": str(package or ""),
                "resolved_from": str(resolved_from or ""),
            },
        )
        user_initiated = (src == "user") and not tainted
        return {
            "user_initiated": user_initiated,
            "exact_match": is_exact and user_initiated,
            "source": src,
            "tainted": bool(tainted),
        }

    def prepare_secure_install(self, package: str, *, mode_value: str = "Root", cancel_event=None, wait_for_result=False, preview_only=False, user_query: str = "", tainted: bool = False) -> dict[str, Any]:
        """Resolve natural-language app names if needed, prepare a real libalpm/apt install preview, and STOP at Polkit/user approval."""
        family, pretty_name = _package_family()
        if family == "debian":
            return self._prepare_debian_install(
                package,
                pretty_name,
                mode_value=mode_value,
                cancel_event=cancel_event,
                wait_for_result=wait_for_result,
                preview_only=preview_only,
                user_query=user_query,
                tainted=tainted,
            )
        raw_input = str(package or "").strip()
        clean = _clean_natural_package_query(raw_input).casefold()
        from ..actions.native_alpm import YAVER_HELPER_PACKAGE
        if clean == YAVER_HELPER_PACKAGE:
            source = self.discover_sources(clean, cancel_event=cancel_event)
            if not source.get("ok"):
                return source
            if self.package_service is not None and callable(self.gui_invoke) and not preview_only:
                if wait_for_result:
                    return self._wait_for_install(clean, cancel_event)
                self.gui_invoke(lambda: self.package_service.prepare("install", clean, "pacman", direct_polkit=False))
            return {
                **source,
                "authorization_required": True,
                "awaiting_approval": not preview_only,
                "executed": False,
            }

        resolved_from = ""
        alternatives: list[dict[str, Any]] = []

        # If input is not a direct exact repo package name (e.g. "Proton VPN"), resolve via distro repo metadata
        needs_resolve = not PKG_NAME_RE.fullmatch(clean)
        if not needs_resolve:
            si_probe = run_safe_argv(["/usr/bin/pacman", "-Si", "--", clean], timeout_s=5.0, cancel_event=cancel_event)
            if si_probe["exit_code"] != 0:
                needs_resolve = True

        if needs_resolve:
            res = self.resolve_package_candidates(raw_input, cancel_event=cancel_event)
            rec = res.get("recommended")
            cands = res.get("candidates") or []
            if res.get("already_installed") and res.get("installed_package"):
                clean = res["installed_package"]
                resolved_from = raw_input
            elif rec and not res.get("ambiguous"):
                clean = rec["package"]
                resolved_from = raw_input
                alternatives = [c for c in cands[1:4] if c["package"] != clean]
            elif cands:
                opts = "\n".join(
                    f"• {c['repo']}/{c['package']} ({c['version']}): {c['description']}" for c in cands[:5]
                )
                return {
                    "ok": False,
                    "verified": True,
                    "already_installed": False,
                    "executed": False,
                    "authorization_required": False,
                    "ambiguous": True,
                    "query": raw_input,
                    "candidates": cands[:5],
                    "error": f"'{raw_input}' için birden fazla uyumlu paket adayı bulundu; hangisinin kurulacağını seçmelisin.",
                    "summary": f"'{raw_input}' için uyumlu depo paketleri bulundu:\n{opts}",
                }
            elif not PKG_NAME_RE.fullmatch(clean):
                fp_note = ""
                if res.get("flatpak_matches"):
                    fp_note = f" Flatpak alternatifi: {', '.join(res['flatpak_matches'][:3])}."
                return {
                    "ok": False,
                    "verified": True,
                    "already_installed": False,
                    "executed": False,
                    "authorization_required": False,
                    "query": raw_input,
                    "error": f"'{raw_input}' için resmî {res['distro']['pretty_name']} / Arch depolarında uyumlu paket bulunamadı.{fp_note}",
                    "summary": f"'{raw_input}' resmî depolarda bulunamadı; güvenli kurulum planı hazırlanamadı.{fp_note}",
                }

        if not PKG_NAME_RE.fullmatch(clean):
            raise PolicyError("Geçersiz paket adı.")
        normalized_mode = "Sadece Öneri" if str(mode_value).strip().lower() in ("advice", "sadece öneri") else "Root"
        # Reuse existing unprivileged package_worker preview logic without mutating the OS!
        from ..actions.package_worker import installed_preview
        inst = installed_preview("install", clean, normalized_mode)
        if inst is not None:
            ver = (inst.get("meta") or {}).get("installedVersion", "")
            return {
                "ok": True,
                "verified": True,
                "already_installed": True,
                "executed": False,
                "authorization_required": False,
                "package": clean,
                "resolved_from": resolved_from,
                "installed_version": ver,
                "summary": f"'{clean}' paketi zaten kurulu ({ver}); yeniden kurulum gerekmiyor.",
            }

        # Check official repo metadata cleanly via pacman -Si (read-only, zero DB write)
        si = run_safe_argv(["/usr/bin/pacman", "-Si", "--", clean], timeout_s=6.0, cancel_event=cancel_event)
        if si["exit_code"] != 0:
            return {
                "ok": False,
                "verified": True,
                "already_installed": False,
                "executed": False,
                "authorization_required": False,
                "package": clean,
                "error": f"'{clean}' paketi resmî CachyOS/Arch depolarında bulunamadı.",
                "summary": f"'{clean}' resmî depolarda bulunamadı; güvenli kurulum planı hazırlanamadı.",
            }
        fields: dict[str, str] = {}
        for ln in si["output"].splitlines():
            if ":" in ln and not ln.startswith(" "):
                k, v = ln.split(":", 1)
                fields[k.strip().lower()] = v.strip()
        repo = fields.get("repository", "official")
        ver = fields.get("version", "")
        dl = fields.get("download size", "")
        inst_sz = fields.get("installed size", "")
        deps = fields.get("depends on", "")

        # "Kurulursa ne değişir, henüz kurma": read-only metadata preview only. No install card,
        # no Polkit prompt, no 150 s wait for an install the user did not ask for.
        if wait_for_result and not preview_only and self.package_service is not None and callable(self.gui_invoke):
            res_wait = self._wait_for_install(
                clean,
                cancel_event,
                direct_polkit=(normalized_mode == "Root"),
                resolved_from=resolved_from,
                user_query=user_query,
                tainted=tainted,
            )
            if resolved_from:
                res_wait["resolved_from"] = resolved_from
            return res_wait

        # Trigger the real PackageService execution preview (routine scoped Root pacman ops proceed directly to Polkit;
        # critical/expanded-scope/Advice ops always preserve explicit Yaver confirmation).
        if self.package_service is not None and callable(self.gui_invoke) and not preview_only:
            try:
                is_root = (normalized_mode == "Root")
                req_ctx = self._package_request_context(
                    capability="packages.prepare_install",
                    package=clean,
                    resolved_from=resolved_from,
                    user_query=user_query,
                    tainted=tainted,
                )
                if hasattr(self.package_service, "set_next_request_context"):
                    self.package_service.set_next_request_context(**req_ctx)
                self.gui_invoke(lambda: self.package_service.prepare("install", clean, "pacman", direct_polkit=is_root))
            except Exception:
                pass

        resolved_line = f"• Doğal dil çözümlemesi: '{resolved_from}' → {repo}/{clean}\n" if resolved_from and resolved_from.casefold() != clean else ""
        alt_line = (
            "• Diğer uyumlu paketler: " + ", ".join(f"{a['repo']}/{a['package']}" for a in alternatives) + "\n"
            if alternatives
            else ""
        )
        return {
            "ok": True,
            "verified": True,
            "already_installed": False,
            "executed": False,
            "authorization_required": True,
            "awaiting_approval": not preview_only,
            "package": clean,
            "resolved_from": resolved_from,
            "alternatives": [a["package"] for a in alternatives],
            "repo": repo,
            "version": ver,
            "download_size": dl,
            "installed_size": inst_sz,
            "depends_on": deps[:300],
            "summary": (
                f"Güvenli paket kurulum önizlemesi hazırlandı — KURULUM HENÜZ UYGULANMADI (kullanıcı + Polkit onayı gerekli):\n"
                f"{resolved_line}"
                f"• Paket: {repo}/{clean} ({ver})\n"
                f"• İndirme / Kurulum boyutu: {dl or '?'} / {inst_sz or '?'}\n"
                f"• Bağımlılıklar: {deps[:200] or 'Yok'}\n"
                f"{alt_line}"
                f"• Güvenlik sınırı: Gerçek kurulum yalnızca Root modunda uygulanır. İşlem kartından inceleyebilir ya da Yaver penceresi odaktayken sesli olarak onay verebilir veya iptal edebilirsin; ardından KDE Polkit yetkilendirmesi (#632 yönetim yardımcısı + Snapper/Limine koruması) açılır."
            ),
        }

    def _prepare_debian_install(
        self,
        package: str,
        pretty_name: str,
        *,
        mode_value: str = "Root",
        cancel_event=None,
        wait_for_result: bool = False,
        preview_only: bool = False,
        user_query: str = "",
        tainted: bool = False,
    ) -> dict[str, Any]:
        from ..actions.apt_worker import PKG_NAME_RE as APT_PKG_RE

        raw_input = str(package or "").strip()
        clean = _clean_natural_package_query(raw_input).casefold()
        resolved_from = ""
        alternatives: list[dict[str, Any]] = []

        needs_resolve = not APT_PKG_RE.fullmatch(clean)
        if not needs_resolve:
            inst_v, cand_v = _apt_cache_policy(clean, cancel_event=cancel_event)
            if not inst_v and not cand_v:
                needs_resolve = True

        if needs_resolve:
            res = self.resolve_package_candidates(raw_input, cancel_event=cancel_event)
            rec = res.get("recommended")
            cands = res.get("candidates") or []
            if res.get("already_installed") and res.get("installed_package"):
                clean = res["installed_package"]
                resolved_from = raw_input
            elif rec and not res.get("ambiguous"):
                clean = rec["package"]
                resolved_from = raw_input
                alternatives = [c for c in cands[1:4] if c["package"] != clean]
            elif cands:
                opts = "\n".join(
                    f"• apt/{c['package']} ({c.get('version', '')}): {c['description']}" for c in cands[:5]
                )
                return {
                    "ok": False,
                    "verified": True,
                    "already_installed": False,
                    "executed": False,
                    "authorization_required": False,
                    "ambiguous": True,
                    "query": raw_input,
                    "candidates": cands[:5],
                    "error": f"'{raw_input}' için birden fazla uyumlu paket adayı bulundu; hangisinin kurulacağını seçmelisin.",
                    "summary": f"'{raw_input}' için uyumlu depo paketleri bulundu:\n{opts}",
                }
            elif not APT_PKG_RE.fullmatch(clean):
                fp_note = f" Flatpak alternatifi: {', '.join(res['flatpak_matches'][:3])}." if res.get("flatpak_matches") else ""
                return {
                    "ok": False,
                    "verified": True,
                    "already_installed": False,
                    "executed": False,
                    "authorization_required": False,
                    "query": raw_input,
                    "error": f"'{raw_input}' için resmî {pretty_name} depolarında uyumlu paket bulunamadı.{fp_note}",
                    "summary": f"'{raw_input}' resmî depolarda bulunamadı; güvenli kurulum planı hazırlanamadı.{fp_note}",
                }

        if not APT_PKG_RE.fullmatch(clean):
            raise PolicyError("Geçersiz paket adı.")

        normalized_mode = "Sadece Öneri" if str(mode_value).strip().lower() in ("advice", "sadece öneri") else "Root"
        installed_ver = _dpkg_installed_version(clean, cancel_event=cancel_event)
        if installed_ver:
            return {
                "ok": True,
                "verified": True,
                "already_installed": True,
                "executed": False,
                "authorization_required": False,
                "package": clean,
                "resolved_from": resolved_from,
                "installed_version": installed_ver,
                "summary": f"'{clean}' paketi zaten kurulu ({installed_ver}); yeniden kurulum gerekmiyor.",
            }

        fields = _apt_cache_show_fields(clean, cancel_event=cancel_event)
        if not fields:
            return {
                "ok": False,
                "verified": True,
                "already_installed": False,
                "executed": False,
                "authorization_required": False,
                "package": clean,
                "error": f"'{clean}' paketi resmî {pretty_name} depolarında bulunamadı.",
                "summary": f"'{clean}' resmî depolarda bulunamadı; güvenli kurulum planı hazırlanamadı.",
            }
        ver = fields.get("version", "")
        dl = fields.get("size", "")
        inst_sz = fields.get("installed-size", "")
        deps = fields.get("depends", "")

        if wait_for_result and not preview_only and self.package_service is not None and callable(self.gui_invoke):
            res_wait = self._wait_for_install(
                clean,
                cancel_event,
                provider="apt",
                scope="system",
                direct_polkit=(normalized_mode == "Root"),
                resolved_from=resolved_from,
                user_query=user_query,
                tainted=tainted,
            )
            if resolved_from:
                res_wait["resolved_from"] = resolved_from
            return res_wait

        if self.package_service is not None and callable(self.gui_invoke) and not preview_only:
            try:
                is_root = (normalized_mode == "Root")
                req_ctx = self._package_request_context(
                    capability="packages.prepare_install",
                    package=clean,
                    resolved_from=resolved_from,
                    user_query=user_query,
                    tainted=tainted,
                )
                if hasattr(self.package_service, "set_next_request_context"):
                    self.package_service.set_next_request_context(**req_ctx)
                self.gui_invoke(lambda: self.package_service.prepare("install", clean, "apt", "system", direct_polkit=is_root))
            except Exception:
                pass

        resolved_line = f"• Doğal dil çözümlemesi: '{resolved_from}' → apt/{clean}\n" if resolved_from and resolved_from.casefold() != clean else ""
        alt_line = (
            "• Diğer uyumlu paketler: " + ", ".join(f"apt/{a['package']}" for a in alternatives) + "\n"
            if alternatives
            else ""
        )
        return {
            "ok": True,
            "verified": True,
            "already_installed": False,
            "executed": False,
            "authorization_required": True,
            "awaiting_approval": not preview_only,
            "package": clean,
            "resolved_from": resolved_from,
            "alternatives": [a["package"] for a in alternatives],
            "repo": "apt",
            "version": ver,
            "download_size": dl,
            "installed_size": inst_sz,
            "depends_on": deps[:300],
            "summary": (
                f"Güvenli paket kurulum önizlemesi hazırlandı — KURULUM HENÜZ UYGULANMADI (kullanıcı + Polkit onayı gerekli):\n"
                f"{resolved_line}"
                f"• Paket: apt/{clean} ({ver})\n"
                f"• İndirme / Kurulum boyutu: {dl or '?'} / {inst_sz or '?'}\n"
                f"• Bağımlılıklar: {deps[:200] or 'Yok'}\n"
                f"{alt_line}"
                f"• Güvenlik sınırı: Gerçek kurulum yalnızca Root modunda uygulanır. İşlem kartından onayladığında sistemin Polkit yetkilendirmesi açılır; şifren Yaver'e girmez."
            ),
        }

    def _wait_for_install(self, package, cancel_event, *, direct_polkit: bool = False, provider: str = "pacman", scope: str = "system", resolved_from: str = "", user_query: str = "", tainted: bool = False):
        service = self.package_service
        done = threading.Event()
        operation = {}
        terminal = {"Tamamlandı", "Kısmen tamamlandı", "Başarısız", "İptal edildi", "Reddedildi"}

        def receive(identity, title, state, text):
            if identity == service._operation_id and identity == operation.get("id", identity) and state in terminal:
                operation.update(state=state)
                done.set()

        def start():
            if service.active or (cancel_event and cancel_event.is_set()):
                return False
            service.operationChanged.connect(receive)
            try:
                req_ctx = self._package_request_context(
                    capability="packages.prepare_install",
                    package=package,
                    resolved_from=resolved_from,
                    user_query=user_query,
                    tainted=tainted,
                )
                use_direct = bool(direct_polkit and provider in ("pacman", "apt") and req_ctx["user_initiated"])
                if hasattr(service, "set_next_request_context"):
                    service.set_next_request_context(**req_ctx)
                started_ok = (
                    service.prepare("install", package, provider, scope, direct_polkit=use_direct)
                    if use_direct
                    else service.prepare("install", package, provider, scope)
                )
                if started_ok:
                    operation["id"] = service._operation_id
                    return True
            finally:
                if "id" not in operation:
                    service.operationChanged.disconnect(receive)
            return False

        if not self.gui_invoke(start):
            return {"ok": False, "verified": False, "summary": "Paket önizlemesi başlatılamadı."}
        deadline = time.monotonic() + 150.0
        try:
            while not done.wait(0.15):
                if (cancel_event and cancel_event.is_set()) or time.monotonic() >= deadline:
                    return {"ok": False, "verified": False,
                            "summary": "Paket işleminin son doğrulaması bu turda alınamadı."}
            if operation["state"] != "Tamamlandı":
                return {"ok": False, "verified": False, "summary": f"Paket işlemi · {operation['state']}."}
            result = self.verify_installed_app(package, cancel_event=cancel_event)
            verified = bool(result.get("installed_version"))
            return dict(result, ok=verified, verified=verified, executed=verified, operation_id=operation["id"])
        finally:
            def detach():
                service.operationChanged.disconnect(receive)
                if not done.is_set() and service._operation_id == operation["id"]:
                    service.cancel()
            self.gui_invoke(detach)

    def prepare_system_update(
        self,
        *,
        mode_value: str = "Root",
        preview_only: bool = False,
        user_request: str = "",
        cancel_event=None,
    ) -> dict[str, Any]:
        """Inspect pending system updates + Btrfs/Snapper/Limine backup safeguards via existing PackageService
        pipeline and present the real PackageReview approval card without mutating the OS."""
        import platform
        import tempfile
        from ..actions.native_alpm import Alpm
        from ..actions.package_policy import make_review
        from ..actions.package_worker import backup_inventory, refresh_preview
        from .task_context import extract_user_constraints

        normalized_mode = "Sadece Öneri" if str(mode_value).strip().lower() in ("advice", "sadece öneri") else "Root"
        _ureq = str(user_request or "")
        _explicit_ro_update = bool(re.search(
            r"\b(?:kurma|indirme|uygulama|yükleme|sadece\s+(?:incele|kontrol|özet|listele|bak)|"
            r"yalnızca\s+(?:incele|kontrol|özet|listele|bak)|bekleyen\s+.*(?:var\s*mı|neler))\b",
            _ureq,
            re.I,
        ))
        read_only_requested = bool(preview_only) or _explicit_ro_update or (
            "read_only_no_system_mutation" in extract_user_constraints(user_request)
        )
        if normalized_mode == "Sadece Öneri" and not read_only_requested:
            return {
                "ok": False,
                "verified": True,
                "executed": False,
                "authorization_required": False,
                "error": "Sadece Öneri modunda sistem güncellemesi başlatılmaz. Root moduna geçilmesi gerekir.",
                "summary": "Sadece Öneri modunda sistem güncellemesi çalıştırılmaz. Güncelleme önizlemesi ve onaylı uygulama için Root moduna geç.",
            }
        try:
            os_rel = platform.freedesktop_os_release()
            distro = str(os_rel.get("PRETTY_NAME") or os_rel.get("NAME") or "Linux").strip()
        except OSError:
            distro = "Linux"

        backup_note = backup_inventory()
        changes: list[dict[str, Any]] = []
        fresh = False
        review: dict[str, Any] = {}
        with tempfile.TemporaryDirectory(prefix="yaver-update-agent-preview-") as tmpdir:
            private_db = Path(tmpdir) / "database"
            fresh = refresh_preview(private_db)
            adapter = None
            try:
                adapter = Alpm(preview_database=private_db if fresh else None)
                changes = adapter.prepare("update", "")
                review = make_review("update", "", normalized_mode, changes)
            finally:
                if adapter is not None:
                    adapter.close()

        # Trigger the real PackageService execution preview ONLY when the user did not ask for a read-only preview,
        # and ALWAYS stop at the PackageReview approval card (direct_polkit=False) so Polkit never pops up
        # unexpectedly without explicit owner confirmation.
        ui_card_triggered = False
        if not read_only_requested and normalized_mode == "Root" and self.package_service is not None and callable(self.gui_invoke):
            try:
                self.gui_invoke(lambda: self.package_service.prepare("update", "", "pacman", direct_polkit=False))
                ui_card_triggered = True
            except Exception:
                ui_card_triggered = False

        total_dl = sum(max(0, int(r.get("download", 0) or 0)) for r in changes)
        total_dl_mib = round(total_dl / (1024 * 1024), 1) if total_dl else 0.0
        risk = int(review.get("risk", 2)) if review else 2
        from .system_ops import build_structured_updates
        enriched = build_structured_updates(changes, fetch_local_meta=bool(changes), cancel_event=cancel_event)
        _jump_rank = {"major": 0, "minor": 1, "patch": 2, "pkgrel": 3}
        _prioritized_updates = sorted(
            list(enriched["structured_updates"]),
            key=lambda u: (
                0 if u.get("reboot_required") else (1 if u.get("session_restart_recommended") else 2),
                _jump_rank.get(str(u.get("version_jump") or ""), 4),
                str(u.get("name") or ""),
            ),
        )
        lines = [
            f"Sistem güncelleme önizlemesi hazırlandı — GÜNCELLEME HENÜZ UYGULANMADI (açık onay + Polkit gerekli):",
            f"• Dağıtım / Paket yöneticisi: {distro} · pacman (libalpm)",
            f"• Bekleyen paket değişikliği: {len(changes)} paket" + (f" · Toplam indirme: {total_dl_mib} MiB" if total_dl_mib else ""),
            f"• Depo yenileme durumu: {'Güncel checkupdates önizlemesi' if fresh else 'Yerel depo önbelleği (onayda güncel depolar doğrulanır)'}",
            f"• Risk düzeyi: {'R3 — Kritik sistem/çekirdek/sürücü paketleri içeriyor' if risk >= 3 else 'R2 — Rutin sistem güncellemesi'}",
            f"• Yedek / Kurtarma denetimi: {backup_note}",
        ]
        if enriched["reboot_required"]:
            lines.append("• Yeniden başlatma: Gerekli (" + "; ".join(enriched["reboot_reasons"][:4]) + ")")
        elif enriched["session_restart_recommended"]:
            lines.append("• Yeniden başlatma: Tam yeniden başlatma gerekmez; oturum yenileme önerilir (" + "; ".join(enriched["session_restart_reasons"][:4]) + ")")
        elif changes:
            lines.append("• Yeniden başlatma: Bekleyen paketlerde çekirdek/temel sistem yeniden başlatma gereksinimi görünmüyor.")
        for u in _prioritized_updates[:20]:
            jump = u.get("version_jump") or ""
            tag = f" [{jump}]" if jump else ""
            rb = " · yeniden başlatma" if u.get("reboot_required") else (" · oturum yenileme" if u.get("session_restart_recommended") else "")
            lines.append(f"  - {u.get('name', '?')}: {u.get('old_version') or 'yeni'} → {u.get('new_version') or 'kaldırılacak'}{tag}{rb}")
        if len(changes) > 20:
            lines.append(f"  + {len(changes) - 20} paket daha (tam liste işlem kartında).")
        if ui_card_triggered:
            lines.append(
                "• Onay kartı sohbette açıldı: İşlem kartından inceleyebilir ya da sesli olarak onay verebilir "
                "veya iptal edebilirsin; onay sonrasında KDE Polkit şifre ekranı açılır."
            )

        return {
            "ok": True,
            "verified": True,
            "executed": False,
            "authorization_required": True,
            "awaiting_approval": not read_only_requested,
            "ui_approval_card_opened": ui_card_triggered,
            "distro": distro,
            "package_manager": "pacman",
            "fresh_metadata": fresh,
            "pending_count": len(changes),
            "total_download_bytes": total_dl,
            "risk": risk,
            "backup_status": backup_note,
            "sample_changes": changes[:40],
            "structured_updates": _prioritized_updates[:40],
            "reboot_required": enriched["reboot_required"],
            "reboot_reasons": enriched["reboot_reasons"],
            "session_restart_recommended": enriched["session_restart_recommended"],
            "session_restart_reasons": enriched["session_restart_reasons"],
            "summary": "\n".join(lines),
        }

    def verify_installed_app(self, package: str, *, app_name: str = "", cancel_event=None) -> dict[str, Any]:
        """Independently verify package installation, binary presence, and desktop launcher availability."""
        clean = package.strip().casefold()
        if not PKG_NAME_RE.fullmatch(clean):
            raise PolicyError("Geçersiz paket adı.")
        if callable(self.controlled_verifier):
            cv = self.controlled_verifier(clean, app_name=app_name)
            if isinstance(cv, dict):
                return cv
        family, _pretty_name = _package_family()
        installed_ver = ""
        if family == "debian":
            installed_ver = _dpkg_installed_version(clean, cancel_event=cancel_event)
        else:
            qres = run_safe_argv(["/usr/bin/pacman", "-Q", "--", clean], timeout_s=4.0, cancel_event=cancel_event)
            if qres["exit_code"] == 0 and qres["output"].strip():
                parts = qres["output"].strip().split(None, 1)
                if len(parts) == 2:
                    installed_ver = parts[1]
        bin_name = (app_name or clean).strip().split()[0]
        bin_path = shutil.which(bin_name) or shutil.which(clean) or ""
        if not (installed_ver or bin_path):
            # Programs installed from an official upstream release live outside pacman/PATH.
            release = _external_sources().find_user_release(app_name or clean) or _external_sources().find_user_release(clean)
            if release and release.get("executables"):
                running = _external_sources()._running_from(Path(release["path"]).parent)
                return {
                    "ok": True, "verified": True, "package": clean, "source": "user_release",
                    "installed_version": str(release.get("tag") or ""), "binary_path": release["executables"][0],
                    "repo": release.get("repo"), "running_pids": running[:5],
                    "summary": (f"'{clean}' kullanıcı alanında resmî sürüm olarak kurulu ({release.get('repo')} "
                                f"{release.get('tag')}, yol: {release['executables'][0]})"
                                + (f"; çalışıyor (PID {', '.join(map(str, running[:5]))})." if running
                                   else "; şu an çalışmıyor.")),
                }
        ok = bool(installed_ver or bin_path)
        return {
            "ok": ok,
            "verified": ok,
            "package": clean,
            "installed_version": installed_ver,
            "binary_path": bin_path,
            "summary": (
                f"'{clean}' kurulumu bağımsız olarak doğrulandı (sürüm: {installed_ver or 'ikili'}, yol: {bin_path or 'yok'})."
                if ok
                else f"'{clean}' sistemde kurulu değil; kurulum doğrulanamadı."
            ),
        }

    def inspect_installed_software(
        self,
        *,
        query: str = "",
        category: str = "",
        include_running: bool = True,
        limit: int = 40,
        cancel_event=None,
    ) -> dict[str, Any]:
        """General multi-source installed software discovery across pacman, AUR/foreign, Flatpak, .desktop, user-local/AppImage, and running apps."""
        import psutil

        q_raw = " ".join(str(query or "").strip().split())[:80]
        cat_raw = " ".join(str(category or "").strip().split())[:40]
        q_low = q_raw.casefold()
        cat_low = cat_raw.casefold()
        cat_tokens = set(_CATEGORY_ALIASES.get(cat_low, (cat_low,) if cat_low else ()))
        if not cat_tokens and q_low in _CATEGORY_ALIASES:
            cat_tokens = set(_CATEGORY_ALIASES[q_low])
        max_items = max(1, min(80, int(limit or 40)))

        sources_checked: list[str] = []
        sources_unavailable: list[dict[str, str]] = []

        # 1. Running user application executables (for installed vs running attribution)
        running_exes: dict[str, list[int]] = {}
        if include_running:
            uid = os.getuid() if hasattr(os, "getuid") else -1
            for proc in psutil.process_iter(["pid", "name", "exe", "uids"]):
                try:
                    inf = proc.info
                    if uid >= 0 and inf.get("uids") and inf["uids"].real != uid:
                        continue
                    exe = str(inf.get("exe") or "")
                    keys = {str(inf.get("name") or "").casefold()}
                    if exe:
                        keys.add(Path(exe).name.casefold())
                    for k in keys:
                        if k:
                            running_exes.setdefault(k, []).append(int(inf["pid"]))
                except (psutil.Error, OSError):
                    continue
            sources_checked.append("running_processes")

        # 2. Native pacman (-Qn) & foreign/AUR (-Qm) packages
        native_pkgs: dict[str, str] = {}
        foreign_pkgs: dict[str, str] = {}
        if Path("/usr/bin/pacman").is_file():
            rn = run_safe_argv(["/usr/bin/pacman", "-Qn"], timeout_s=6.0, max_bytes=262144, cancel_event=cancel_event)
            if rn["exit_code"] == 0:
                for ln in rn["output"].splitlines():
                    parts = ln.strip().split(None, 1)
                    if len(parts) == 2:
                        native_pkgs[parts[0]] = parts[1]
                sources_checked.append("pacman_native")
            rm = run_safe_argv(["/usr/bin/pacman", "-Qm"], timeout_s=5.0, max_bytes=131072, cancel_event=cancel_event)
            if rm["exit_code"] == 0:
                for ln in rm["output"].splitlines():
                    parts = ln.strip().split(None, 1)
                    if len(parts) == 2:
                        foreign_pkgs[parts[0]] = parts[1]
                sources_checked.append("pacman_aur_foreign")
        else:
            sources_unavailable.append({"source": "pacman", "reason": "pacman_not_installed"})

        all_pacman = {**native_pkgs, **foreign_pkgs}

        # 3. Flatpak applications (only if flatpak binary exists)
        flatpak_apps: list[dict[str, Any]] = []
        if Path("/usr/bin/flatpak").is_file():
            rf = run_safe_argv(
                ["/usr/bin/flatpak", "list", "--app", "--columns=application,name,version,installation"],
                timeout_s=5.0,
                cancel_event=cancel_event,
            )
            if rf["exit_code"] == 0:
                sources_checked.append("flatpak")
                for ln in rf["output"].splitlines():
                    cols = [c.strip() for c in ln.split("\t")]
                    if len(cols) >= 2 and cols[0]:
                        app_id = cols[0]
                        name = cols[1] or app_id
                        ver = cols[2] if len(cols) > 2 else ""
                        inst = cols[3] if len(cols) > 3 else "flatpak"
                        flatpak_apps.append({
                            "name": name,
                            "id": app_id,
                            "source": f"flatpak ({inst})",
                            "version": parse_arch_version(ver) if ver else {"raw": "", "epoch": "", "upstream_version": "", "package_release": "", "display": ""},
                            "categories": [],
                            "exec": "",
                            "running": app_id.casefold() in running_exes or name.casefold() in running_exes,
                            "status": "running" if (app_id.casefold() in running_exes or name.casefold() in running_exes) else "installed",
                        })
        else:
            sources_unavailable.append({"source": "flatpak", "reason": "flatpak_not_installed"})

        # 4. Desktop entries across standard XDG dirs
        desktop_apps: list[dict[str, Any]] = []
        seen_desktop: set[str] = set()
        xdg_dirs = (
            Path("/usr/share/applications"),
            Path("/usr/local/share/applications"),
            Path.home() / ".local/share/applications",
            Path("/var/lib/flatpak/exports/share/applications"),
            Path.home() / ".local/share/flatpak/exports/share/applications",
        )
        for d in xdg_dirs:
            if not d.is_dir():
                continue
            try:
                fps = sorted(d.glob("*.desktop"))[:500]
            except OSError:
                continue
            for fp in fps:
                if fp.name in seen_desktop:
                    continue
                try:
                    name = ""
                    generic = ""
                    comment = ""
                    cats_raw = ""
                    exec_cmd = ""
                    no_display = False
                    in_main = False
                    for ln in fp.read_text(encoding="utf-8", errors="ignore").splitlines():
                        s = ln.strip()
                        if s.startswith("["):
                            in_main = (s == "[Desktop Entry]")
                            continue
                        if not in_main:
                            continue
                        if not name and s.startswith("Name="):
                            name = s.split("=", 1)[1].strip()[:100]
                        elif not generic and s.startswith("GenericName="):
                            generic = s.split("=", 1)[1].strip()[:100]
                        elif not comment and s.startswith("Comment="):
                            comment = s.split("=", 1)[1].strip()[:160]
                        elif not cats_raw and s.startswith("Categories="):
                            cats_raw = s.split("=", 1)[1].strip()
                        elif not exec_cmd and s.startswith("Exec="):
                            exec_cmd = s.split("=", 1)[1].strip()
                        elif s == "NoDisplay=true" or s == "Hidden=true":
                            no_display = True
                    if no_display or not name:
                        continue
                    seen_desktop.add(fp.name)
                    cats = [c.strip() for c in cats_raw.split(";") if c.strip()]
                    exe_tok = ""
                    if exec_cmd:
                        try:
                            parts = shlex.split(exec_cmd)
                            exe_tok = parts[0] if parts else ""
                            if exe_tok in ("env", "/usr/bin/env"):
                                exe_tok = next((p for p in parts[1:] if "=" not in p and not p.startswith("-")), "")
                        except ValueError:
                            exe_tok = exec_cmd.split()[0]
                    exe_path = shutil.which(exe_tok) or (exe_tok if exe_tok.startswith("/") else "")
                    exe_base = Path(exe_path or exe_tok).name.casefold() if (exe_path or exe_tok) else ""
                    desktop_apps.append({
                        "name": name,
                        "generic_name": generic,
                        "comment": comment,
                        "desktop_id": fp.stem,
                        "desktop_path": str(fp),
                        "categories": cats,
                        "exec": exe_path or exe_tok,
                        "exec_base": exe_base,
                        "running": bool(exe_base and exe_base in running_exes),
                    })
                except OSError:
                    continue
        sources_checked.append("desktop_entries")

        # 5. User-local approved scope (~/.local/bin, ~/Applications, ~/.local/opt/yaver-releases, max depth 2 — never scans personal docs)
        user_local_apps: list[dict[str, Any]] = []
        for udir in (Path.home() / "Applications", Path.home() / ".local/bin"):
            if not udir.is_dir():
                continue
            try:
                for p in sorted(udir.iterdir())[:120]:
                    if p.is_file() and (p.name.casefold().endswith(".appimage") or os.access(p, os.X_OK)):
                        is_ai = p.name.casefold().endswith(".appimage")
                        stem = p.name.casefold()
                        user_local_apps.append({
                            "name": p.name,
                            "id": str(p),
                            "source": "appimage" if is_ai else "user_local_bin",
                            "version": {"raw": "", "epoch": "", "upstream_version": "", "package_release": "", "display": ""},
                            "categories": ["AppImage"] if is_ai else [],
                            "exec": str(p),
                            "running": stem in running_exes or p.stem.casefold() in running_exes,
                            "status": "running" if (stem in running_exes or p.stem.casefold() in running_exes) else "installed",
                        })
            except OSError:
                continue
        try:
            for rel in _external_sources().list_user_releases():
                repo_id = str(rel.get("repo") or "")
                tag = str(rel.get("tag") or "")
                rpath = str(rel.get("path") or "")
                exes = _external_sources()._executables(Path(rpath), repo_id) if rpath else []
                exe0 = exes[0] if exes else ""
                running_rel = bool(_external_sources()._running_from(Path(rpath).parent)) if rpath else False
                user_local_apps.append({
                    "name": repo_id.split("/")[-1] if "/" in repo_id else repo_id,
                    "id": repo_id,
                    "source": "yaver_user_release",
                    "version": {"raw": tag, "epoch": "", "upstream_version": tag, "package_release": "", "display": tag},
                    "categories": ["UserRelease"],
                    "exec": exe0,
                    "running": running_rel,
                    "status": "running" if running_rel else "installed",
                })
        except Exception:
            pass
        sources_checked.append("user_local_and_appimage")

        # 6. Games installed through Steam: its own library records are exact, the window only shows icons.
        steam_apps: list[dict[str, Any]] = []
        steam_unready = 0
        try:
            from ..actions.steam import SteamLibrary
            library = SteamLibrary()
            for game in {g["appid"]: g for g in library.discover()}.values():
                support = bool(re.match(r"(?i)(?:proton\b|steam linux runtime|steamworks common)", game["name"]))
                steam_apps.append({
                    "name": game["name"],
                    "id": f"steam:{game['appid']}",
                    "source": "steam_bileşeni" if support else "steam_oyunu",
                    "version": {"raw": "", "epoch": "", "upstream_version": "", "package_release": "", "display": "kurulu"},
                    "categories": ["SteamRuntime"] if support else ["Game"],
                    "exec": game["executable"],
                    "running": False,
                    "status": "installed",
                })
            steam_unready = len({Path(x).name for x in library.problems if Path(x).name.startswith("appmanifest_")})
            if library.checked and any((root / "steamapps").is_dir() for root in library.checked):
                sources_checked.append("steam_kütüphanesi")
        except (OSError, ValueError, ImportError):
            sources_unavailable.append({"source": "steam", "reason": "kayıtlar okunamadı"})

        # Match & enrich items based on query / category
        items: list[dict[str, Any]] = []
        matched_pkg_names: set[str] = set()

        def _matches_filter(name: str, extra: str, cats: list[str]) -> bool:
            cats_low = {c.casefold() for c in cats}
            hay = f"{name} {extra} {' '.join(cats)}".casefold()
            if cat_tokens:
                if not (cats_low & cat_tokens or any(t in hay for t in cat_tokens)):
                    return False
                if q_low and q_low not in cat_tokens and q_low not in hay:
                    return False
                return True
            if q_low:
                return q_low in hay
            return True

        # Enrich matching desktop entries with pacman -Qo package & normalized Arch version
        desktop_matches = [
            d for d in desktop_apps
            if _matches_filter(d["name"], f"{d['generic_name']} {d['comment']} {d['desktop_id']} {d['exec_base']}", d["categories"])
        ]
        # Bounded ownership lookup via pacman -Qo (only for matched desktop executables & desktop files)
        pkg_owner_cache: dict[str, str] = {}
        if Path("/usr/bin/pacman").is_file() and desktop_matches:
            probe_paths = []
            for d in desktop_matches[:max_items]:
                if d["exec"] and d["exec"].startswith("/") and Path(d["exec"]).exists():
                    probe_paths.append(d["exec"])
                elif d["desktop_path"].startswith("/usr/"):
                    probe_paths.append(d["desktop_path"])
            if probe_paths:
                ro = run_safe_argv(["/usr/bin/pacman", "-Qo"] + probe_paths[:30], timeout_s=5.0, cancel_event=cancel_event)
                for ln in ro["output"].splitlines():
                    m = re.search(r"^(.+?)\s+is owned by\s+(\S+)\s+(\S+)", ln.strip())
                    if m:
                        pkg_owner_cache[m.group(1).strip()] = m.group(2).strip()

        for d in desktop_matches[:max_items]:
            pkg = pkg_owner_cache.get(d["exec"]) or pkg_owner_cache.get(d["desktop_path"]) or ""
            if not pkg and d["exec_base"] in all_pacman:
                pkg = d["exec_base"]
            raw_ver = all_pacman.get(pkg, "") if pkg else ""
            src = (
                "pacman_aur_foreign" if pkg in foreign_pkgs
                else ("pacman_native" if pkg in native_pkgs else "desktop_entry")
            )
            if pkg:
                matched_pkg_names.add(pkg)
            items.append({
                "name": d["name"],
                "package": pkg,
                "desktop_id": d["desktop_id"],
                "source": src,
                "version": parse_arch_version(raw_ver),
                "categories": d["categories"][:6],
                "exec": d["exec"],
                "running": d["running"],
                "status": "running" if d["running"] else "installed",
            })

        # Add matching Flatpak & user-local/AppImage items
        for fa in steam_apps + flatpak_apps + user_local_apps:
            if _matches_filter(fa["name"], fa.get("id", ""), fa.get("categories", [])):
                items.append(fa)

        # Direct pacman / AUR package matches (even without a .desktop entry, e.g. CLI tools/browsers/libraries)
        if q_low and q_low not in _CATEGORY_ALIASES and all_pacman:
            for pkg, raw_ver in sorted(all_pacman.items()):
                if pkg in matched_pkg_names:
                    continue
                if q_low in pkg.casefold():
                    src = "pacman_aur_foreign" if pkg in foreign_pkgs else "pacman_native"
                    is_run = pkg.casefold() in running_exes
                    items.append({
                        "name": pkg,
                        "package": pkg,
                        "desktop_id": "",
                        "source": src,
                        "version": parse_arch_version(raw_ver),
                        "categories": [],
                        "exec": shutil.which(pkg) or "",
                        "running": is_run,
                        "status": "running" if is_run else "installed",
                    })
                    if len(items) >= max_items:
                        break

        items = items[:max_items]
        lines = [
            f"Kurulu Yazılım Envanteri (sorgu: '{q_raw or '*'}', kategori: '{cat_raw or '*'}', bulunan: {len(items)}):",
            f"• Taranan kaynaklar: {', '.join(sources_checked)}",
        ]
        if sources_unavailable:
            lines.append("• Sistemde mevcut olmayan kaynaklar: " + ", ".join(f"{u['source']} ({u['reason']})" for u in sources_unavailable))
        lines.append(f"• Toplam paket sayıları: resmî pacman {len(native_pkgs)}, AUR/yabancı {len(foreign_pkgs)}, Flatpak {len(flatpak_apps)}, masaüstü girdisi {len(desktop_apps)}, kullanıcı-yerel/AppImage {len(user_local_apps)}")
        for it in items[:25]:
            ver_obj = it.get("version") or {}
            ver_str = ver_obj.get("display") or "sürüm doğrulanamadı"
            pkg_str = f" · paket: {it['package']}" if it.get("package") and it["package"] != it["name"] else ""
            run_str = " [çalışıyor]" if it.get("running") else ""
            lines.append(f"  - {it['name']}: {ver_str} [{it['source']}{pkg_str}]{run_str}")
        if steam_apps or steam_unready:
            games = sum(1 for g in steam_apps if g["source"] == "steam_oyunu")
            lines.append(f"• Steam: {games} oyun kurulu" + (
                f"; {steam_unready} kayıt güncelleme bekliyor veya tam kurulu değil" if steam_unready else "") + ".")
        if not items:
            lines.append("  (Belirtilen filtreyle eşleşen kurulu yazılım bulunamadı.)")

        return {
            "ok": True,
            "verified": True,
            "query": q_raw,
            "category": cat_raw,
            "count": len(items),
            "items": items,
            "sources_checked": sources_checked,
            "sources_unavailable": sources_unavailable,
            "totals": {
                "pacman_native": len(native_pkgs),
                "pacman_aur_foreign": len(foreign_pkgs),
                "flatpak": len(flatpak_apps),
                "desktop_entries": len(desktop_apps),
                "user_local_and_appimage": len(user_local_apps),
            },
            "summary": "\n".join(lines),
        }

    def prepare_secure_uninstall(
        self,
        package: str,
        *,
        mode_value: str = "Root",
        cancel_event=None,
        user_query: str = "",
        tainted: bool = False,
    ) -> dict[str, Any]:
        """Resolve an installed app across pacman/.desktop/Flatpak, check reverse dependencies, and prepare removal preview."""
        raw_input = str(package or "").strip()
        clean = _clean_natural_package_query(raw_input).casefold()
        if not clean or len(clean) > 80:
            raise PolicyError("Geçersiz uygulama veya paket adı.")
        normalized_mode = "Sadece Öneri" if str(mode_value).strip().lower() in ("advice", "sadece öneri") else "Root"
        family, pretty_name = _package_family()
        if family == "debian":
            return self._prepare_debian_uninstall(raw_input, clean, pretty_name, normalized_mode, cancel_event=cancel_event, user_query=user_query, tainted=tainted)

        # 1. Resolve installed target across pacman, .desktop -> pacman -Qo, and Flatpak (no hardcoded apps)
        provider = ""
        target_id = ""
        installed_ver = ""
        scope = "system"
        inv = self.inspect_installed_software(query=raw_input, include_running=False, limit=25, cancel_event=cancel_event)
        items = list(inv.get("items") or [])
        exact_pacman = run_safe_argv(["/usr/bin/pacman", "-Q", "--", clean], timeout_s=4.0, cancel_event=cancel_event) if PKG_NAME_RE.fullmatch(clean) else {"exit_code": 1, "output": ""}
        if exact_pacman["exit_code"] == 0 and exact_pacman["output"].strip():
            parts = exact_pacman["output"].strip().split(None, 1)
            provider = "pacman"
            target_id = parts[0]
            installed_ver = parts[1] if len(parts) > 1 else ""
        else:
            # Check Flatpak apps first if exact match or only Flatpak installed
            fp_matches = [it for it in items if str(it.get("source") or "").startswith("flatpak")]
            pac_matches = [it for it in items if it.get("package") and str(it.get("source") or "").startswith("pacman")]
            if pac_matches:
                best = pac_matches[0]
                provider = "pacman"
                target_id = str(best["package"])
                installed_ver = str((best.get("version") or {}).get("raw") or "")
            elif fp_matches:
                best = fp_matches[0]
                provider = "flatpak"
                target_id = str(best.get("id") or "")
                installed_ver = str((best.get("version") or {}).get("raw") or "")
                scope = "user" if "user" in str(best.get("source") or "").lower() else "system"
            else:
                # Try resolving natural-language repo name and check if that resolved package is installed
                try:
                    res = self.resolve_package_candidates(raw_input, cancel_event=cancel_event)
                    if res.get("already_installed") and res.get("installed_package"):
                        provider = "pacman"
                        target_id = str(res["installed_package"])
                        installed_ver = str(res.get("installed_version") or "")
                except Exception:
                    pass

        if not provider or not target_id:
            return {
                "ok": False,
                "verified": True,
                "executed": False,
                "authorization_required": False,
                "query": raw_input,
                "error": f"'{raw_input}' için sistemde kurulu uyumlu bir pacman veya Flatpak paketi bulunamadı.",
                "summary": f"'{raw_input}' sistemde kurulu görünmüyor; kaldırma planı hazırlanmadı.",
            }

        from ..actions.app_cleanup import (
            compute_target_unused_deps,
            discover_app_residuals,
            discover_related_installed_packages,
            inspect_pacman_package_metadata,
        )
        from ..actions.package_policy import assess_package_risk

        required_by: list[str] = []
        pkg_meta: dict[str, Any] = {}
        risk_info: dict[str, Any] = {"risk": 2, "blocked": False, "critical_system": False, "secret_service_provider": False, "reasons": []}
        if provider == "pacman":
            pkg_meta = inspect_pacman_package_metadata(target_id)
            required_by = list(pkg_meta.get("required_by") or ())
            risk_info = assess_package_risk(target_id, operation="remove", metadata=pkg_meta, required_by=required_by)
            if risk_info["blocked"]:
                return {
                    "ok": False,
                    "verified": True,
                    "executed": False,
                    "authorization_required": False,
                    "provider": provider,
                    "package": target_id,
                    "risk_assessment": risk_info,
                    "error": "; ".join(risk_info["reasons"]) or f"'{target_id}' korunan temel paket olduğu için kaldırılamaz.",
                    "summary": "; ".join(risk_info["reasons"]) or f"'{target_id}' korunan temel paket olduğu için kaldırılamaz.",
                }

        related_pkgs = discover_related_installed_packages(target_id, query=raw_input, provider=provider)
        related_names = [str(r["name"]) for r in related_pkgs if r.get("name") and r["name"] != target_id]
        all_target_packages = [target_id, *related_names]
        unused_deps = compute_target_unused_deps(all_target_packages, provider=provider)
        residuals = discover_app_residuals(
            target_id,
            provider=provider,
            app_id=target_id if provider == "flatpak" else "",
            extra_packages=related_names,
        )

        ui_card_opened = False
        if normalized_mode == "Root" and self.package_service is not None and callable(self.gui_invoke):
            try:
                req_ctx = self._package_request_context(
                    capability="packages.prepare_uninstall",
                    package=target_id,
                    resolved_from=raw_input if raw_input.casefold() != target_id.casefold() else "",
                    user_query=user_query,
                    tainted=tainted,
                    exact_match=(clean == target_id),
                )
                if hasattr(self.package_service, "set_next_request_context"):
                    self.package_service.set_next_request_context(**req_ctx)
                direct_ok = (provider == "pacman")
                if len(all_target_packages) > 1 and provider == "pacman":
                    self.gui_invoke(lambda: self.package_service.prepare("remove", target_id, provider, scope, packages=all_target_packages, direct_polkit=direct_ok))
                else:
                    self.gui_invoke(lambda: self.package_service.prepare("remove", target_id, provider, scope, direct_polkit=direct_ok))
                ui_card_opened = True
            except Exception:
                ui_card_opened = False

        dep_note = (
            f"• Bağımlı paket uyarısı: {', '.join(required_by[:8])} bu pakete bağımlı.\n"
            if required_by else "• Bağımlı paket: Bilinen zorunlu ters bağımlılık yok.\n"
        )
        risk_note = (
            f"• Risk değerlendirmesi (düzey {risk_info['risk']}): " + " ".join(risk_info["reasons"]) + "\n"
            if risk_info.get("reasons") else ""
        )
        related_note = (
            f"• Aynı uygulamaya ait ilişkili paketler ({len(related_names)}): {', '.join(related_names[:10])}\n"
            if related_names else ""
        )
        sys_units = list(residuals.get("system_units_owned") or ())
        svc_note = (
            f"• İlişkili sistem servisleri: {', '.join(sys_units[:8])}\n"
            if sys_units else ""
        )
        unused_note = (
            f"• Artık kullanılmayacak hedef bağımlılıkları ({len(unused_deps)}): {', '.join(d['name'] for d in unused_deps[:8])}\n"
            if unused_deps else "• Hedefe özel artık bağımlılık yok (paylaşılan bağımlılıklar korunur).\n"
        )
        residual_note = (
            f"• Uygulamaya özel kalıntılar ({residuals['total_items']} öğe, tek onayla temizlenir): "
            + ", ".join(
                p["path"]
                for k in ("config_paths", "cache_paths", "data_paths", "desktop_entries", "user_services")
                for p in (residuals.get(k) or ())
            )[:240] + "\n"
            if residuals.get("total_items") else "• Uygulamaya özel kullanıcı kalıntısı tespit edilmedi.\n"
        )
        mode_note = (
            "Sadece Öneri modunda kaldırma yürütülmez; önizleme yalnızca salt okunur bilgi sunar."
            if normalized_mode == "Sadece Öneri"
            else (
                "Tam kaldırma önizleme kartı açıldı; açık onay ve gerekli yetkilendirme (Polkit + snapshot koruması) olmadan hiçbir paket veya kalıntı silinmez."
                if ui_card_opened
                else "Tam kaldırma önizlemesi hazırlandı; açık kullanıcı onayı ve Polkit olmadan paket kaldırılmaz."
            )
        )
        return {
            "ok": True,
            "verified": True,
            "executed": False,
            "authorization_required": normalized_mode == "Root",
            "awaiting_approval": normalized_mode == "Root",
            "ui_approval_card_opened": ui_card_opened,
            "provider": provider,
            "scope": scope,
            "package": target_id,
            "packages": all_target_packages,
            "related_packages": related_pkgs,
            "installed_version": installed_ver,
            "required_by": required_by[:12],
            "risk_assessment": risk_info,
            "unused_dependencies": unused_deps[:20],
            "residuals": residuals,
            "summary": (
                f"Tam kaldırma önizlemesi hazırlandı — KALDIRMA HENÜZ UYGULANMADI:\n"
                f"• Hedef: {provider}/{target_id}" + (f" ({installed_ver})" if installed_ver else "") + f" · kapsam: {scope}\n"
                f"{related_note}"
                f"{svc_note}"
                f"{risk_note}"
                f"{dep_note}"
                f"{unused_note}"
                f"{residual_note}"
                f"• Korunan veriler: {residuals.get('protected_note', '')}\n"
                f"• Güvenlik sınırı: {mode_note}"
            ),
        }

    def _prepare_debian_uninstall(
        self,
        raw_input: str,
        clean: str,
        pretty_name: str,
        normalized_mode: str,
        *,
        cancel_event=None,
        user_query: str = "",
        tainted: bool = False,
    ) -> dict[str, Any]:
        from ..actions.apt_worker import PKG_NAME_RE as APT_PKG_RE, _is_protected_package

        target_id = ""
        installed_ver = ""
        if APT_PKG_RE.fullmatch(clean):
            installed_ver = _dpkg_installed_version(clean, cancel_event=cancel_event)
            if installed_ver:
                target_id = clean
        if not target_id:
            try:
                res = self.resolve_package_candidates(raw_input, cancel_event=cancel_event)
                if res.get("already_installed") and res.get("installed_package"):
                    target_id = str(res["installed_package"])
                    installed_ver = str(res.get("installed_version") or "")
            except Exception:
                pass
        if not target_id:
            return {
                "ok": False,
                "verified": True,
                "executed": False,
                "authorization_required": False,
                "query": raw_input,
                "error": f"'{raw_input}' için sistemde kurulu uyumlu bir apt paketi bulunamadı.",
                "summary": f"'{raw_input}' sistemde kurulu görünmüyor; kaldırma planı hazırlanmadı.",
            }
        if _is_protected_package(target_id):
            msg = f"Koruma altındaki sistem paketi ({target_id}) kaldırılamaz."
            return {
                "ok": False,
                "verified": True,
                "executed": False,
                "authorization_required": False,
                "provider": "apt",
                "package": target_id,
                "error": msg,
                "summary": msg,
            }
        required_by = _apt_cache_rdepends(target_id, cancel_event=cancel_event)
        ui_card_opened = False
        if normalized_mode == "Root" and self.package_service is not None and callable(self.gui_invoke):
            try:
                req_ctx = self._package_request_context(
                    capability="packages.prepare_uninstall",
                    package=target_id,
                    resolved_from=raw_input if raw_input.casefold() != target_id.casefold() else "",
                    user_query=user_query,
                    tainted=tainted,
                    exact_match=(clean == target_id),
                )
                if hasattr(self.package_service, "set_next_request_context"):
                    self.package_service.set_next_request_context(**req_ctx)
                is_direct = (normalized_mode == "Root")
                self.gui_invoke(lambda: self.package_service.prepare("remove", target_id, "apt", "system", direct_polkit=is_direct))
                ui_card_opened = True
            except Exception:
                ui_card_opened = False
        dep_note = (
            f"• Bağımlı paket uyarısı: {', '.join(required_by[:8])} bu pakete bağımlı.\n"
            if required_by else "• Bağımlı paket: Bilinen zorunlu ters bağımlılık yok.\n"
        )
        mode_note = (
            "Sadece Öneri modunda kaldırma yürütülmez; önizleme yalnızca salt okunur bilgi sunar."
            if normalized_mode == "Sadece Öneri"
            else (
                "Kaldırma önizleme kartı açıldı; açık onay ve sistem Polkit yetkilendirmesi olmadan hiçbir paket silinmez."
                if ui_card_opened
                else "Kaldırma önizlemesi hazırlandı; açık kullanıcı onayı ve Polkit olmadan paket kaldırılmaz."
            )
        )
        return {
            "ok": True,
            "verified": True,
            "executed": False,
            "authorization_required": normalized_mode == "Root",
            "awaiting_approval": normalized_mode == "Root",
            "ui_approval_card_opened": ui_card_opened,
            "provider": "apt",
            "scope": "system",
            "package": target_id,
            "packages": [target_id],
            "installed_version": installed_ver,
            "required_by": required_by,
            "summary": (
                f"Kaldırma önizlemesi hazırlandı — KALDIRMA HENÜZ UYGULANMADI ({pretty_name} · apt):\n"
                f"• Hedef: apt/{target_id}" + (f" ({installed_ver})" if installed_ver else "") + " · kapsam: system\n"
                f"{dep_note}"
                f"• Güvenlik sınırı: {mode_note}"
            ),
        }

    def prepare_app_update(
        self,
        package: str,
        *,
        mode_value: str = "Root",
        cancel_event=None,
    ) -> dict[str, Any]:
        """Update a Flatpak app cleanly or enforce rolling-release full-update safety for pacman packages."""
        raw_input = str(package or "").strip()
        if not raw_input:
            return self.prepare_system_update(mode_value=mode_value, cancel_event=cancel_event)
        normalized_mode = "Sadece Öneri" if str(mode_value).strip().lower() in ("advice", "sadece öneri") else "Root"
        inv = self.inspect_installed_software(query=raw_input, include_running=False, limit=15, cancel_event=cancel_event)
        items = list(inv.get("items") or [])
        fp = next((it for it in items if str(it.get("source") or "").startswith("flatpak")), None)
        if fp is not None:
            app_id = str(fp.get("id") or "")
            scope = "user" if "user" in str(fp.get("source") or "").lower() else "system"
            ui_card = False
            if normalized_mode == "Root" and self.package_service is not None and callable(self.gui_invoke):
                try:
                    self.gui_invoke(lambda: self.package_service.prepare("update", app_id, "flatpak", scope))
                    ui_card = True
                except Exception:
                    ui_card = False
            return {
                "ok": True,
                "verified": True,
                "executed": False,
                "authorization_required": normalized_mode == "Root",
                "awaiting_approval": normalized_mode == "Root",
                "ui_approval_card_opened": ui_card,
                "provider": "flatpak",
                "scope": scope,
                "package": app_id,
                "summary": (
                    f"Flatpak uygulama güncelleme önizlemesi hazırlandı: {app_id} ({scope}). "
                    + ("Sadece Öneri modunda uygulanmaz." if normalized_mode == "Sadece Öneri" else "Onay kartı açıldı; açık onay olmadan güncelleme uygulanmaz.")
                ),
            }
        # Rolling-release safety (SECURITY.md §7): never perform partial pacman upgrades.
        if normalized_mode == "Sadece Öneri":
            return {
                "ok": True,
                "verified": True,
                "executed": False,
                "authorization_required": False,
                "provider": "pacman",
                "package": raw_input,
                "summary": (
                    f"Arch/CachyOS sürekli dağıtım güvenlik kuralı gereği '{raw_input}' için tekil kısmi pacman yükseltmesi yapılmaz; "
                    "bütünlük için eşzamanlı tam sistem güncellemesi gerekir. Root moduna geçerek tam güncelleme önizlemesi açabilirsin."
                ),
            }
        sys_res = self.prepare_system_update(mode_value=normalized_mode, cancel_event=cancel_event)
        sys_res["requested_app"] = raw_input
        sys_res["partial_upgrade_prevented"] = True
        sys_res["summary"] = (
            f"Not: Arch/CachyOS üzerinde kısmi pacman yükseltmesi kütüphane uyumsuzluğu doğurabildiği için '{raw_input}' yerine "
            "eşzamanlı tam sistem güncelleme önizlemesi hazırlandı.\n\n" + str(sys_res.get("summary") or "")
        )
        return sys_res

    def inspect_safe_cleanup(self, *, cancel_event=None) -> dict[str, Any]:
        """Read-only inspection of safe cleanup candidates (orphans, pacman pkg cache, unused Flatpak runtimes, user cache size)."""
        orphans: list[str] = []
        if Path("/usr/bin/pacman").is_file():
            rq = run_safe_argv(["/usr/bin/pacman", "-Qdtq"], timeout_s=5.0, cancel_event=cancel_event)
            if rq["exit_code"] == 0 and rq["output"].strip():
                orphans = [ln.strip() for ln in rq["output"].splitlines() if ln.strip()][:80]

        pkg_cache_dir = Path("/var/cache/pacman/pkg")
        pkg_cache_files = 0
        pkg_cache_bytes = 0
        if pkg_cache_dir.is_dir():
            try:
                for entry in os.scandir(pkg_cache_dir):
                    if entry.is_file(follow_symlinks=False):
                        pkg_cache_files += 1
                        try:
                            pkg_cache_bytes += entry.stat(follow_symlinks=False).st_size
                        except OSError:
                            pass
            except OSError:
                pass

        unused_flatpaks: list[str] = []
        if Path("/usr/bin/flatpak").is_file() and not (cancel_event and cancel_event.is_set()):
            rf = run_safe_argv(["/usr/bin/flatpak", "uninstall", "--unused", "--assumeno"], timeout_s=6.0, cancel_event=cancel_event)
            for ln in (rf.get("output") or "").splitlines():
                m = re.match(r"^\s*\d+\.\s+(\S+)", ln)
                if m:
                    unused_flatpaks.append(m.group(1))

        user_cache_dir = Path.home() / ".cache"
        user_cache_bytes = 0
        top_user_caches: list[dict[str, Any]] = []
        if user_cache_dir.is_dir():
            per_dir: list[tuple[int, str]] = []
            try:
                for entry in os.scandir(user_cache_dir):
                    if cancel_event and cancel_event.is_set():
                        break
                    sz = 0
                    try:
                        if entry.is_file(follow_symlinks=False):
                            sz = entry.stat(follow_symlinks=False).st_size
                        elif entry.is_dir(follow_symlinks=False):
                            stack = [entry.path]
                            visited = 0
                            while stack and visited < 4000:
                                cur = stack.pop()
                                try:
                                    for sub in os.scandir(cur):
                                        visited += 1
                                        if sub.is_file(follow_symlinks=False):
                                            sz += sub.stat(follow_symlinks=False).st_size
                                        elif sub.is_dir(follow_symlinks=False):
                                            stack.append(sub.path)
                                except OSError:
                                    continue
                    except OSError:
                        continue
                    user_cache_bytes += sz
                    if sz >= 10 * 1024 * 1024:
                        per_dir.append((sz, entry.name))
            except OSError:
                pass
            per_dir.sort(reverse=True)
            top_user_caches = [{"name": name, "mib": round(sz / (1024 * 1024), 1)} for sz, name in per_dir[:6]]

        pkg_cache_gib = round(pkg_cache_bytes / (1024 ** 3), 2)
        user_cache_gib = round(user_cache_bytes / (1024 ** 3), 2)

        # Bounded metadata-only Trash size check (never reads personal file contents)
        trash_files_dir = Path.home() / ".local" / "share" / "Trash" / "files"
        trash_bytes = 0
        trash_count = 0
        if trash_files_dir.is_dir() and not trash_files_dir.is_symlink():
            try:
                stack = [str(trash_files_dir)]
                visited = 0
                while stack and visited < 4000:
                    cur = stack.pop()
                    try:
                        for sub in os.scandir(cur):
                            visited += 1
                            if sub.is_symlink():
                                continue
                            if sub.is_file(follow_symlinks=False):
                                trash_count += 1
                                trash_bytes += sub.stat(follow_symlinks=False).st_size
                            elif sub.is_dir(follow_symlinks=False):
                                stack.append(sub.path)
                    except OSError:
                        continue
            except OSError:
                pass
        trash_mib = round(trash_bytes / (1024 * 1024), 1)
        trash_summary = f"{trash_mib} MiB ({trash_count} öğe)" if trash_count else "Boş (0 öğe)"

        payload = {
            "ok": True,
            "verified": True,
            "executed": False,
            "orphans": orphans,
            "orphan_count": len(orphans),
            "pacman_cache_files": pkg_cache_files,
            "pacman_cache_bytes": pkg_cache_bytes,
            "pacman_cache_gib": pkg_cache_gib,
            "unused_flatpaks": unused_flatpaks,
            "user_cache_bytes": user_cache_bytes,
            "user_cache_gib": user_cache_gib,
            "top_user_caches": top_user_caches,
            "trash_count": trash_count,
            "trash_bytes": trash_bytes,
            "trash_mib": trash_mib,
        }
        from ..local_router import format_cleanup_inspection_answer
        rich_summary, spoken_lead = format_cleanup_inspection_answer(
            payload, disk_hogs={"trash_summary": trash_summary}
        )
        payload["summary"] = rich_summary
        payload["spoken_text"] = spoken_lead
        return payload

    def preview_safe_cleanup(
        self,
        *,
        targets: list[str] | tuple[str, ...],
        keep_versions: int = 2,
        cache_apps: list[str] | tuple[str, ...] = (),
        orphan_packages: list[str] | tuple[str, ...] = (),
    ) -> dict[str, Any]:
        from ..actions.cleanup import preview_cleanup
        return preview_cleanup(
            targets,
            keep_versions=keep_versions,
            cache_apps=cache_apps,
            orphan_packages=orphan_packages,
        )

    def execute_safe_cleanup(
        self,
        *,
        targets: list[str] | tuple[str, ...],
        keep_versions: int = 2,
        cache_apps: list[str] | tuple[str, ...] = (),
        orphan_packages: list[str] | tuple[str, ...] = (),
        mode_value: str = "Root",
    ) -> dict[str, Any]:
        normalized_mode = "Sadece Öneri" if str(mode_value).strip().lower() in ("advice", "sadece öneri") else "Root"
        if normalized_mode == "Sadece Öneri":
            raise PolicyError("Sadece Öneri modunda temizlik yürütülemez; yalnızca önizleme alınabilir.")
        from ..actions.cleanup import execute_cleanup
        return execute_cleanup(
            targets,
            keep_versions=keep_versions,
            cache_apps=cache_apps,
            orphan_packages=orphan_packages,
            admin_service=self.admin_service,
            package_service=self.package_service,
            gui_invoke=self.gui_invoke,
        )

    def register_capabilities(self, registry: CapabilityRegistry) -> None:
        specs = [
            CapabilitySpec(
                name="packages.software_inventory",
                title_tr="Kurulu yazılımları ve sürümlerini çoklu kaynaklardan keşfet",
                description_tr="Resmî pacman, AUR/yabancı paketler, Flatpak, .desktop girdileri, kullanıcı-yerel/AppImage ve çalışan süreçlerden kurulu uygulamaları listeler; Arch sürümlerini epoch/üst-akış/paket-revizyonu olarak ayrıştırır.",
                category="packages",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "maxLength": 80},
                        "category": {"type": "string", "maxLength": 40},
                        "include_running": {"type": "boolean"},
                        "limit": {"type": "integer", "minimum": 1, "maximum": 80},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.inspect_installed_software(
                    query=str(p.get("query", "")),
                    category=str(p.get("category", "")),
                    include_running=bool(p.get("include_running", True)),
                    limit=int(p.get("limit", 40)),
                    cancel_event=h.cancel_event,
                ),
                source="packages",
            ),
            CapabilitySpec(
                name="packages.discover_sources",
                title_tr="Uygulama/paket kurulum kaynaklarını keşfet",
                description_tr="Uygulamanın kurulu olup olmadığını denetler; resmî CachyOS/Arch depoları, Flatpak ve AUR/üst akış seçeneklerini riskleriyle listeler.",
                category="packages",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={
                    "type": "object",
                    "required": ["query"],
                    "properties": {"query": {"type": "string", "minLength": 1, "maxLength": 60}},
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.discover_sources(str(p["query"]), cancel_event=h.cancel_event),
                source="packages",
            ),
            CapabilitySpec(
                name="packages.discover_external_sources",
                title_tr="Resmî depoda olmayan yazılım için AUR ve resmî üst akış sürümlerini keşfet",
                description_tr=(
                    "Resmî depoda bulunmayan bir uygulama için AUR RPC'den topluluk paketlerini (oy, bakımcı, "
                    "güncellik) ve projenin resmî GitHub Releases sürümünü, bu makineye uygun Linux arşivini ve "
                    "yayıncı SHA-256 özetini salt okunur getirir. Kısaltma/takma ad için sohbet bağlamından tam adı "
                    "çıkar ve query olarak ver; üst akış biliniyorsa repo='sahip/depo' ver."
                ),
                category="packages",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                timeout_s=30.0,
                input_schema={
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "maxLength": 60},
                        "repo": {"type": "string", "maxLength": 201},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: _external_sources().discover_external_sources(
                    str(p.get("query", "")), repo=str(p.get("repo", ""))),
                source="packages",
            ),
            CapabilitySpec(
                name="packages.install_user_release",
                title_tr="Resmî sürüm arşivini SHA-256 doğrulayarak kullanıcı alanına kur",
                description_tr=(
                    "Resmî depoda olmayan bir programı, projenin resmî GitHub sürümündeki Linux dosyasından (arşiv "
                    "veya AppImage) ~/.local/opt/yaver-releases altına kurar. Yalnız yayıncının SHA-256 özetini "
                    "verdiği dosya indirilir ve doğrulanır; yayıncı imzası varsa GitHub hesabındaki anahtarla "
                    "denetlenir (geçersiz imza kurulumu durdurur). AppImage çevrimdışı kum havuzunda açılır (FUSE "
                    "gerekmez); paketin kendi menü kaydı ve simgesiyle KDE uygulama menüsüne eklenir; eksik "
                    "kütüphaneler raporlanır. Root gerekmez, sistem dosyası değişmez, kurulumda program çalıştırılmaz. "
                    "Grafik uygulama için uygun dosyayı (AppImage/arşiv, komut satırı sürümü değil) asset ile seç. "
                    "Önce packages_discover_external_sources ile repo, lisans ve dosya adını doğrula."
                ),
                category="packages",
                risk=RiskLevel.MEDIUM,
                read_only=False,
                reversible=False,
                idempotent=True,
                requires_approval_in_root=True,
                timeout_s=240.0,
                input_schema={
                    "type": "object",
                    "required": ["repo"],
                    "properties": {
                        "repo": {"type": "string", "minLength": 3, "maxLength": 201},
                        "asset": {"type": "string", "maxLength": 200},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: _external_sources().install_user_release(
                    str(p["repo"]), str(p.get("asset", "")), cancel_event=h.cancel_event),
                source="packages",
            ),
            CapabilitySpec(
                name="packages.run_user_release",
                title_tr="Kullanıcı alanına kurulan resmî sürümü çevrimdışı kum havuzunda çalıştır ve doğrula",
                description_tr=(
                    "packages_install_user_release ile ~/.local/opt/yaver-releases altına kurulmuş bir "
                    "komut satırı aracını ağ erişimi kapalı Bubblewrap kum havuzunda çalıştırır ve çıktısını "
                    "doğrular (ör. --version veya çalışma alanındaki örnek dosya üzerinde). Yalnız Yaver kurulum "
                    "kaydı olan ikilileri çalıştırır; sistem dosyalarını değiştirmez. Kum havuzunda dosya sistemi "
                    "salt okunurdur: program bir çıktı dosyası üretecekse (PDF, resim, dışa aktarım) output_dir ile "
                    "gizli olmayan bir kullanıcı klasörü ver (ör. ~/Belgeler); yalnız o klasör yazılabilir olur, "
                    "program orada çalışır ve dosya adını göreli ver. Oluşan dosyalar sonuçta listelenir."
                ),
                category="packages",
                risk=RiskLevel.MEDIUM,
                read_only=False,
                reversible=True,
                idempotent=True,
                requires_approval_in_root=True,
                timeout_s=30.0,
                input_schema={
                    "type": "object",
                    "required": ["repo"],
                    "properties": {
                        "repo": {"type": "string", "minLength": 3, "maxLength": 201},
                        "args": {
                            "type": "array",
                            "maxItems": 24,
                            "items": {"type": "string", "maxLength": 400},
                        },
                        "executable": {"type": "string", "maxLength": 120},
                        "stdin_text": {"type": "string", "maxLength": 32768},
                        "timeout_s": {"type": "number", "minimum": 1, "maximum": 15},
                        "output_dir": {"type": "string", "maxLength": 400},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: _external_sources().run_user_release(
                    str(p["repo"]),
                    list(p.get("args") or ()),
                    executable=str(p.get("executable", "")),
                    stdin_text=str(p.get("stdin_text", "")),
                    workspace_root=Path(str(ctx.get("workspace_root"))) if ctx.get("workspace_root") else None,
                    timeout_s=float(p.get("timeout_s", 10.0) or 10.0),
                    cancel_event=h.cancel_event,
                    output_dir=str(p.get("output_dir", "") or ""),
                ),
                source="packages",
            ),
            CapabilitySpec(
                name="packages.remove_user_release",
                title_tr="Kullanıcı alanına kurulan resmî sürümü kaldır (çöpe taşır)",
                description_tr=(
                    "packages_install_user_release ile ~/.local/opt/yaver-releases altına kurulan programı ve "
                    "menü başlatıcısını çöpe taşır (geri yüklenebilir). Yalnız Yaver kurulum kaydı olan klasöre "
                    "dokunur; program çalışıyorsa önce kapatılmasını ister. Sistem paketleri için "
                    "packages_prepare_uninstall kullan."
                ),
                category="packages",
                risk=RiskLevel.MEDIUM,
                read_only=False,
                reversible=True,
                idempotent=False,
                requires_approval_in_root=True,
                timeout_s=60.0,
                input_schema={
                    "type": "object",
                    "required": ["repo"],
                    "properties": {"repo": {"type": "string", "minLength": 3, "maxLength": 201}},
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: _external_sources().remove_user_release(str(p["repo"])),
                source="packages",
            ),
            CapabilitySpec(
                name="packages.build_user_release_from_source",
                title_tr="Hazır Linux dosyası olmayan GitHub projesini kaynaktan derleyip kullanıcı alanına kur",
                description_tr=(
                    "Projenin yayımlanmış sürüm etiketinin (sürüm yoksa en yeni etiketin) GitHub kaynak arşivini "
                    "indirir, SHA-256'sını kayda alır, derleme sistemini (Cargo, Go, Meson, CMake, Autotools, Make) "
                    "tanır ve ağı kapalı Bubblewrap kum havuzunda düşük öncelikle derleyip ~/.local/opt/yaver-releases "
                    "altına kurar; yalnız kilit dosyasındaki bağımlılık indirme adımı ağa çıkar ve proje kodu "
                    "çalıştırmaz. Eksik derleme aracı varsa paket adlarını bildirir, kendisi kurmaz. Grafik "
                    "programlar KDE menüsüne eklenir. Yalnız hazır dosya yoksa kullan; önce "
                    "packages_discover_external_sources ile depo, lisans ve sürümü doğrula. Program bir işlev için "
                    "isteğe bağlı derleme özelliği istediğini söylerse (ör. 'compile with --enable-cairo') features "
                    "ile ver: Autotools için --enable-X/--with-X, Meson/CMake için -DSEÇENEK=değer; aynı sürüm o "
                    "özelliklerle yeniden derlenir, eski derleme Çöp'e taşınır. Özelliğin sistem kütüphanesi yoksa "
                    "configure hatası olduğu gibi bildirilir."
                ),
                category="packages",
                risk=RiskLevel.MEDIUM,
                read_only=False,
                reversible=False,
                idempotent=True,
                requires_approval_in_root=True,
                timeout_s=1600.0,
                input_schema={
                    "type": "object",
                    "required": ["repo"],
                    "properties": {
                        "repo": {"type": "string", "minLength": 3, "maxLength": 201},
                        "tag": {"type": "string", "maxLength": 100},
                        "features": {"type": "array", "maxItems": 12,
                                     "items": {"type": "string", "minLength": 4, "maxLength": 100}},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: _source_build().build_user_release_from_source(
                    str(p["repo"]), str(p.get("tag", "")), cancel_event=h.cancel_event,
                    features=[str(f) for f in (p.get("features") or [])]),
                source="packages",
            ),
            CapabilitySpec(
                name="packages.update_user_release",
                title_tr="Kullanıcı alanındaki GitHub kurulumunu güncelle (eski sürüm çöpe)",
                description_tr=(
                    "packages_install_user_release veya packages_build_user_release_from_source ile kurulan programın "
                    "yayımlanan en yeni sürümünü aynı yöntemle (özet/imza doğrulamalı dosya ya da kum havuzunda "
                    "derleme) kurar, menü başlatıcısını yeni sürüme çevirir ve eski sürümü çöpe taşır (geri "
                    "yüklenebilir). Program çalışıyorsa önce kapatılmasını ister. Yalnız denetlemek için "
                    "check_only=true ver (hiçbir şey değişmez)."
                ),
                category="packages",
                risk=RiskLevel.MEDIUM,
                read_only=False,
                reversible=True,
                idempotent=True,
                requires_approval_in_root=True,
                timeout_s=1600.0,
                input_schema={
                    "type": "object",
                    "required": ["repo"],
                    "properties": {
                        "repo": {"type": "string", "minLength": 3, "maxLength": 201},
                        "check_only": {"type": "boolean"},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: _external_sources().update_user_release(
                    str(p["repo"]), cancel_event=h.cancel_event, check_only=bool(p.get("check_only", False))),
                source="packages",
            ),
            CapabilitySpec(
                name="packages.repair_user_release_launcher",
                title_tr="Yaver'in kurduğu GitHub programının menü başlatıcısını onar (indirme yok)",
                description_tr=(
                    "packages_install_user_release veya packages_build_user_release_from_source ile daha önce kurulmuş "
                    "bir programın KDE menü başlatıcısını kurulu dosyalardan yeniden üretir (grafik/terminal algısı, "
                    "simge, paket içi masaüstü kaydı) ve menüyü yeniler. İndirme yapmaz, program dosyalarına dokunmaz; "
                    "yalnız Yaver kurulum kaydı olan depolar için çalışır. Başlatıcı yanlış türdeyse (ör. grafik uygulama "
                    "terminal programı sanıldıysa) önce bunu kullan."
                ),
                category="packages",
                risk=RiskLevel.LOW,
                read_only=False,
                reversible=True,
                idempotent=True,
                requires_approval_in_root=False,
                timeout_s=120.0,
                input_schema={
                    "type": "object",
                    "required": ["repo"],
                    "properties": {"repo": {"type": "string", "minLength": 3, "maxLength": 201}},
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: _external_sources().repair_user_release_launcher(str(p["repo"])),
                source="packages",
            ),
            CapabilitySpec(
                name="packages.prepare_system_update",
                title_tr="Sistem güncelleme önizlemesi",
                description_tr="Güncelleme önizlemesi (salt okunur).",
                category="packages",
                # LOW risk here strictly covers unprivileged preview + opening the mandatory R3 PackageReview/Polkit card.
                # read_only=False still hides & blocks it completely in Advice mode; actual OS write requires R3 card + Polkit.
                risk=RiskLevel.LOW,
                read_only=False,
                reversible=True,
                idempotent=True,
                requires_approval_in_root=False,
                input_schema={
                    "type": "object",
                    "properties": {
                        "preview_only": {
                            "type": "boolean",
                            "default": False,
                            "description": "True: yalnız salt okunur önizleme.",
                        },
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.prepare_system_update(
                    mode_value=str(getattr(ctx.get("mode"), "value", ctx.get("mode", "Root"))),
                    preview_only=bool(p.get("preview_only", False)),
                    user_request=str(ctx.get("user_text") or ctx.get("request") or ""),
                    cancel_event=h.cancel_event,
                ),
                source="packages",
            ),
            CapabilitySpec(
                name="packages.prepare_install",
                title_tr="Paket kurulumunu başlat",
                description_tr="preview_only=true: yalnız sürüm/boyut/bağımlılık önizlemesi, kurulum başlatmaz. Aksi hâlde resmî depodan veya Yaver yardımcı paketi için imzalı yerel depodan önizleme açar, ayrı kullanıcı ve Polkit onayını bekler. Gerçek sonuç geldikten sonra kurulu sürümü doğrular ve aynı göreve döner.",
                timeout_s=160.0,
                category="packages",
                risk=RiskLevel.LOW,
                read_only=False,
                reversible=True,
                idempotent=True,
                requires_approval_in_root=False,
                input_schema={
                    "type": "object",
                    "required": ["package"],
                    "properties": {
                        "package": {"type": "string", "minLength": 1, "maxLength": 80},
                        "preview_only": {"type": "boolean"},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.prepare_secure_install(
                    str(p["package"]),
                    mode_value=str(getattr(ctx.get("mode"), "value", ctx.get("mode", "Root"))),
                    cancel_event=h.cancel_event,
                    wait_for_result=True,
                    preview_only=bool(p.get("preview_only", False)),
                    user_query=str(ctx.get("user_query") or ctx.get("user_text") or ""),
                    tainted=bool(ctx.get("tainted", False)),
                ),
                source="packages",
            ),
            CapabilitySpec(
                name="packages.prepare_uninstall",
                title_tr="Uygulama/paket kaldırmayı başlat",
                description_tr="Doğal dil uygulama adını kurulu pacman, .desktop ve Flatpak kaynaklarından çözümler, ters bağımlılıkları denetler ve onay+Polkit kartını açar; açık onay olmadan paket kaldırmaz.",
                category="packages",
                risk=RiskLevel.LOW,
                read_only=False,
                reversible=False,
                idempotent=True,
                requires_approval_in_root=False,
                input_schema={
                    "type": "object",
                    "required": ["package"],
                    "properties": {"package": {"type": "string", "minLength": 1, "maxLength": 80}},
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.prepare_secure_uninstall(
                    str(p["package"]),
                    mode_value=str(getattr(ctx.get("mode"), "value", ctx.get("mode", "Root"))),
                    cancel_event=h.cancel_event,
                    user_query=str(ctx.get("user_query") or ctx.get("user_text") or ""),
                    tainted=bool(ctx.get("tainted", False)),
                ),
                source="packages",
            ),
            CapabilitySpec(
                name="packages.prepare_app_update",
                title_tr="Uygulama güncelleme önizlemesi hazırla (kısmi yükseltme korumalı)",
                description_tr="Flatpak uygulamalarını doğrudan güncelleme önizlemesine bağlar; Arch/CachyOS pacman uygulamalarında kısmi yükseltme yerine güvenli tam sistem güncelleme önizlemesi hazırlar.",
                category="packages",
                risk=RiskLevel.LOW,
                read_only=False,
                reversible=True,
                idempotent=True,
                requires_approval_in_root=False,
                input_schema={
                    "type": "object",
                    "properties": {"package": {"type": "string", "maxLength": 80}},
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.prepare_app_update(
                    str(p.get("package", "")),
                    mode_value=str(getattr(ctx.get("mode"), "value", ctx.get("mode", "Root"))),
                    cancel_event=h.cancel_event,
                ),
                source="packages",
            ),
            CapabilitySpec(
                name="packages.inspect_cleanup",
                title_tr="Yetim paket, önbellek ve kullanılmayan çalışma zamanı temizlik adaylarını incele",
                description_tr="Salt okunur olarak yetim pacman paketlerini, /var/cache/pacman/pkg boyutunu, kullanılmayan Flatpak çalışma zamanlarını ve ~/.cache boyutunu raporlar; hiçbir şey silmez.",
                category="packages",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={"type": "object", "properties": {}, "additionalProperties": False},
                handler=lambda p, ctx, h: self.inspect_safe_cleanup(cancel_event=h.cancel_event),
                source="packages",
            ),
            CapabilitySpec(
                name="packages.preview_cleanup",
                title_tr="Seçili temizlik hedefleri için kapsamlı salt okunur önizleme hazırla",
                description_tr="pacman_cache (paccache -d -k N), orphans, unused_flatpak, seçili app_caches ve trash hedefleri için silinecek öğeleri, tahmini kazanılacak alanı, Polkit gereksinimini ve geri alınamazlık uyarısını önizler; hiçbir şey silmez.",
                category="packages",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={
                    "type": "object",
                    "required": ["targets"],
                    "properties": {
                        "targets": {
                            "type": "array",
                            "minItems": 1,
                            "maxItems": 5,
                            "items": {"type": "string", "enum": ["pacman_cache", "orphans", "unused_flatpak", "app_caches", "trash"]},
                        },
                        "keep_versions": {"type": "integer", "minimum": 1, "maximum": 10},
                        "cache_apps": {"type": "array", "maxItems": 20, "items": {"type": "string", "maxLength": 96}},
                        "orphan_packages": {"type": "array", "maxItems": 30, "items": {"type": "string", "maxLength": 80}},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.preview_safe_cleanup(
                    targets=list(p.get("targets") or ()),
                    keep_versions=int(p.get("keep_versions", 2)),
                    cache_apps=list(p.get("cache_apps") or ()),
                    orphan_packages=list(p.get("orphan_packages") or ()),
                ),
                source="packages",
            ),
            CapabilitySpec(
                name="packages.execute_cleanup",
                title_tr="Temizlik hedeflerini yürüt ve kazanılan alanı doğrula",
                description_tr="Açık kullanıcı onayı sonrası seçili güvenli temizlik hedeflerini yerel desteklenen mekanizmalarla (paccache/Polkit, yetim paket onay kartı/Snapper, flatpak uninstall --unused, seçili ~/.cache klasörleri, çöp kutusu) yürütür ve gerçek kazanılan alanı bağımsız doğrular.",
                category="packages",
                risk=RiskLevel.MEDIUM,
                read_only=False,
                reversible=False,
                idempotent=False,
                requires_approval_in_root=True,
                timeout_s=160.0,
                input_schema={
                    "type": "object",
                    "required": ["targets"],
                    "properties": {
                        "targets": {
                            "type": "array",
                            "minItems": 1,
                            "maxItems": 5,
                            "items": {"type": "string", "enum": ["pacman_cache", "orphans", "unused_flatpak", "app_caches", "trash"]},
                        },
                        "keep_versions": {"type": "integer", "minimum": 1, "maximum": 10},
                        "cache_apps": {"type": "array", "maxItems": 20, "items": {"type": "string", "maxLength": 96}},
                        "orphan_packages": {"type": "array", "maxItems": 30, "items": {"type": "string", "maxLength": 80}},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.execute_safe_cleanup(
                    targets=list(p.get("targets") or ()),
                    keep_versions=int(p.get("keep_versions", 2)),
                    cache_apps=list(p.get("cache_apps") or ()),
                    orphan_packages=list(p.get("orphan_packages") or ()),
                    mode_value=str(getattr(ctx.get("mode"), "value", ctx.get("mode", "Root"))),
                ),
                source="packages",
            ),
            CapabilitySpec(
                name="packages.verify_installed",
                title_tr="Paket ve uygulama kurulumunu bağımsız doğrula",
                description_tr="Paketin `pacman -Q` ve yürütülebilir yol üzerinden gerçekten kurulu olduğunu bağımsız kontrol eder.",
                category="packages",
                risk=RiskLevel.READ_ONLY,
                read_only=True,
                idempotent=True,
                input_schema={
                    "type": "object",
                    "required": ["package"],
                    "properties": {
                        "package": {"type": "string", "minLength": 1, "maxLength": 80},
                        "app_name": {"type": "string", "maxLength": 60},
                    },
                    "additionalProperties": False,
                },
                handler=lambda p, ctx, h: self.verify_installed_app(
                    str(p["package"]), app_name=str(p.get("app_name", "")), cancel_event=h.cancel_event
                ),
                source="packages",
            ),
        ]
        for spec in specs:
            registry.register(spec, replace=True)
