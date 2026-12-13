"""Public, bounded release discovery starting from package and project metadata."""
from datetime import date, datetime, timezone
from http.client import HTTPException
import json
import os
import re
import subprocess
from urllib.parse import quote, unquote, urlencode, urlsplit
import xml.etree.ElementTree as ET

from .news_agenda import TZ
from .relevance import fold
from .web import read_document, read_page
from ..time_format import TURKEY_TZ

_ARCH = 'https://archlinux.org'
_FORGE = 'https://api.github.com'
_GITLAB = 'https://gitlab.com'
_PYPI = 'https://pypi.org'
_IDENTIFIER = r'[a-z0-9][a-z0-9_.+\-]{1,79}'
_IDENTIFIER_MULTI = r'[a-z0-9][a-z0-9_.+\-]{1,40}?(?: [a-z0-9][a-z0-9_.+\-]{1,35}?)?'
_REPO_PATH = re.compile(r'/([A-Za-z0-9_.-]+)/([A-Za-z0-9_.-]+)(?:/releases(?:/.*)?|/)?')
_GITLAB_PATH = re.compile(r'/([A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+){1,3})(?:/-/releases(?:/.*)?|/)?')
_VERSION = re.compile(r'v?\d+(?:\.\d+){1,5}(?:[.+-][a-z0-9.]+)?', re.I)
_UNSTABLE = re.compile(r'(?:alpha|beta|preview|nightly|canary|unstable|snapshot|dev\d*|rc\d*)', re.I)
_ASK = (
    r'(?:(?:en )?(?:son|guncel|stabil|kararli) (?:(?:stabil|kararli) )?(?:surum|versiyon)(?:u|um|u nedir)?(?: kac| ne| nedir| hangisi)?'
    r'|guncel mi|guncellendi mi)'
)
_ERRORS = (OSError, ValueError, HTTPException)

# Maintainable project identity & component mapping (NEVER hardcodes version numbers!).
# Distinguishes upstream project name, distribution component/meta-package, and official upstream channel.
PROJECT_IDENTITY_CATALOG: dict[str, dict[str, object]] = {
    'kde plasma': {
        'canonical': 'KDE Plasma',
        'aliases': ('kde plasma', 'plasma', 'kde'),
        'arch_package': 'plasma-desktop',
        'package_kind': 'component_package',
        'local_packages': ('plasma-desktop', 'plasma-workspace'),
        'upstream_kind': 'kde_plasma',
        'official_url': 'https://kde.org/announcements/',
    },
    'gnome': {
        'canonical': 'GNOME',
        'aliases': ('gnome', 'gnome desktop', 'gnome shell'),
        'arch_package': 'gnome-shell',
        'package_kind': 'component_package',
        'local_packages': ('gnome-shell',),
        'upstream_kind': 'gitlab_host',
        'gitlab_host': 'gitlab.gnome.org',
        'gitlab_path': 'GNOME/gnome-shell',
        'official_url': 'https://release.gnome.org/',
    },
    'mesa': {
        'canonical': 'Mesa',
        'aliases': ('mesa', 'mesa 3d', 'mesa3d'),
        'arch_package': 'mesa',
        'package_kind': 'package',
        'local_packages': ('mesa',),
        'upstream_kind': 'mesa_relnotes',
        'gitlab_host': 'gitlab.freedesktop.org',
        'gitlab_path': 'mesa/mesa',
        'official_url': 'https://docs.mesa3d.org/relnotes.html',
    },
    'linux kernel': {
        'canonical': 'Linux çekirdeği',
        'aliases': ('linux kernel', 'linux cekirdegi', 'linux cekirdek', 'kernel'),
        'arch_package': 'linux',
        'package_kind': 'package',
        'local_packages': ('linux-cachyos', 'linux', 'linux-lts'),
        'upstream_kind': 'kernel_org',
        'official_url': 'https://www.kernel.org/',
    },
    'pipewire': {
        'canonical': 'PipeWire',
        'aliases': ('pipewire',),
        'arch_package': 'pipewire',
        'package_kind': 'package',
        'local_packages': ('pipewire',),
        'upstream_kind': 'gitlab_host',
        'gitlab_host': 'gitlab.freedesktop.org',
        'gitlab_path': 'pipewire/pipewire',
        'github_mirror': ('PipeWire', 'pipewire'),
        'official_url': 'https://pipewire.org/',
    },
    'firefox': {
        'canonical': 'Firefox',
        'aliases': ('firefox', 'mozilla firefox'),
        'arch_package': 'firefox',
        'package_kind': 'package',
        'local_packages': ('firefox',),
        'upstream_kind': 'mozilla_firefox',
        'official_url': 'https://www.firefox.com/en-US/releases/',
    },
    'blender': {
        'canonical': 'Blender',
        'aliases': ('blender',),
        'arch_package': 'blender',
        'package_kind': 'package',
        'local_packages': ('blender',),
        'upstream_kind': 'arch_only',
        'official_url': 'https://www.blender.org/download/releases/',
    },
    'libreoffice': {
        'canonical': 'LibreOffice',
        'aliases': ('libreoffice', 'libre office'),
        'arch_package': 'libreoffice-fresh',
        'package_kind': 'package',
        'local_packages': ('libreoffice-fresh', 'libreoffice-still'),
        'upstream_kind': 'arch_only',
        'official_url': 'https://www.libreoffice.org/download/release-notes/',
    },
    'kdenlive': {
        'canonical': 'Kdenlive',
        'aliases': ('kdenlive',),
        'arch_package': 'kdenlive',
        'package_kind': 'package',
        'local_packages': ('kdenlive',),
        'upstream_kind': 'gitlab_host',
        'gitlab_host': 'invent.kde.org',
        'gitlab_path': 'multimedia/kdenlive',
        'official_url': 'https://kdenlive.org/en/news/',
    },
    'cachyos': {
        'canonical': 'CachyOS',
        'aliases': ('cachyos', 'cachy os'),
        'arch_package': '',
        'package_kind': 'distribution',
        'local_packages': ('cachyos-hooks',),
        'upstream_kind': 'cachyos_release',
        'official_url': 'https://cachyos.org/category/release/',
    },
}

_ALIAS_TO_CATALOG_KEY: dict[str, str] = {
    alias: key
    for key, entry in PROJECT_IDENTITY_CATALOG.items()
    for alias in entry['aliases']
}


def resolve_project_identity(raw_name: str) -> dict[str, object] | None:
    """Resolve an upstream project name or alias to its structured identity and package metadata."""
    key = ' '.join(fold(raw_name or '').strip(' ?!.').split())
    cat_key = _ALIAS_TO_CATALOG_KEY.get(key)
    if cat_key:
        return dict(PROJECT_IDENTITY_CATALOG[cat_key], catalog_key=cat_key)
    return None


def parse_version_parts(raw: str) -> dict[str, object]:
    """Structured semantic/Arch version parser preserving epoch, numeric tuple, prerelease channel, and pkgrel."""
    text = str(raw or '').strip()
    epoch = 0
    rest = text
    m_ep = re.match(r'^(\d+):(.+)$', rest)
    if m_ep:
        epoch = int(m_ep.group(1))
        rest = m_ep.group(2)
    pkgrel = ''
    # Split trailing Arch pkgrel (e.g. -1, -2.1) without eating hyphenated prereleases like -rc1 or -cachyos
    m_rel = re.match(r'^(.+?)-(\d+(?:\.\d+)?)$', rest)
    if m_rel:
        rest, pkgrel = m_rel.group(1), m_rel.group(2)
    core = rest.lstrip('vV')
    # Strip known distro/tag prefixes like 'mesa-' or 'kde-'
    m_num = re.search(r'(\d+(?:\.\d+){1,4})([a-z0-9._+-]*)', core, re.I)
    if not m_num:
        return {
            'raw': text, 'epoch': epoch, 'upstream': core, 'numbers': (),
            'channel': 'unknown', 'prerelease_rank': 0, 'suffix': '', 'pkgrel': pkgrel,
        }
    nums = tuple(int(p) for p in m_num.group(1).split('.'))
    suffix = (m_num.group(2) or '').strip()
    low_suf = suffix.lower()
    if re.search(r'(?:nightly|canary|dev|git|snapshot)', low_suf):
        channel, pre_rank = 'development', -3
    elif re.search(r'(?:alpha|^a\d)', low_suf):
        channel, pre_rank = 'alpha', -2
    elif re.search(r'(?:beta|^b\d)', low_suf):
        channel, pre_rank = 'beta', -1
    elif re.search(r'(?:rc\d*|preview)', low_suf):
        channel, pre_rank = 'rc', -1
    elif len(nums) >= 3 and nums[2] >= 80:
        # KDE Gear / Plasma / Freedesktop prerelease convention: .80 = beta, .90+ = RC
        channel, pre_rank = ('rc' if nums[2] >= 90 else 'beta'), -1
    else:
        channel, pre_rank = 'stable', 0
    return {
        'raw': text,
        'epoch': epoch,
        'upstream': m_num.group(1) + (suffix if pre_rank < 0 else ''),
        'numbers': nums,
        'channel': channel,
        'prerelease_rank': pre_rank,
        'suffix': suffix,
        'pkgrel': pkgrel,
    }


def compare_versions(a: str, b: str) -> int | None:
    """Compare two software versions semantically (-1 if a < b, 0 if equal upstream, +1 if a > b, None if incomparable).

    Never uses naive string comparison, never compares distribution epochs directly against
    upstream semantic versions, and properly orders prereleases below stable releases.
    """
    pa, pb = parse_version_parts(a), parse_version_parts(b)
    na, nb = list(pa['numbers']), list(pb['numbers'])
    if not na or not nb:
        return None
    # Guard against comparing date-based releases (YYYY.MM.DD) directly against small semver tuples
    if (na[0] >= 2000 and nb[0] < 2000) or (nb[0] >= 2000 and na[0] < 2000):
        return None
    max_len = max(len(na), len(nb))
    na += [0] * (max_len - len(na))
    nb += [0] * (max_len - len(nb))
    if na != nb:
        return -1 if na < nb else 1
    ra, rb = int(pa['prerelease_rank']), int(pb['prerelease_rank'])
    if ra != rb:
        return -1 if ra < rb else 1
    return 0


def _vercmp_segment_key(seg: str) -> list[tuple[int, int | str]]:
    """Split an Arch pkgver/pkgrel string into alternating numeric/alpha tokens for vercmp-compatible ordering."""
    out: list[tuple[int, int | str]] = []
    for tok in re.findall(r'\d+|[a-zA-Z]+', str(seg or '')):
        if tok.isdigit():
            out.append((1, int(tok)))
        else:
            out.append((0, tok.lower()))
    return out


def compare_arch_versions(a: str, b: str) -> dict[str, object]:
    """Compare two Arch/CachyOS package versions using Arch `vercmp` semantics (epoch -> pkgver -> pkgrel).

    Explicitly separates distribution epoch/pkgrel differences from upstream semantic version differences
    so e.g. CachyOS `3:26.3.1-5` vs Arch Extra `1:26.3.1-3` is explained accurately rather than misread.
    """
    pa, pb = parse_version_parts(a), parse_version_parts(b)
    ep_a, ep_b = int(pa['epoch']), int(pb['epoch'])
    up_cmp = compare_versions(a, b)
    if ep_a != ep_b:
        arch_cmp = -1 if ep_a < ep_b else 1
    elif up_cmp is not None and up_cmp != 0:
        arch_cmp = up_cmp
    else:
        ka = _vercmp_segment_key(str(pa['pkgrel'] or '0'))
        kb = _vercmp_segment_key(str(pb['pkgrel'] or '0'))
        arch_cmp = -1 if ka < kb else (1 if ka > kb else 0)
    return {
        'arch_cmp': arch_cmp,
        'upstream_cmp': up_cmp,
        'same_upstream': up_cmp == 0,
        'epoch_a': ep_a,
        'epoch_b': ep_b,
        'epoch_differs': ep_a != ep_b,
        'pkgrel_a': str(pa['pkgrel'] or ''),
        'pkgrel_b': str(pb['pkgrel'] or ''),
        'upstream_a': str(pa['upstream'] or ''),
        'upstream_b': str(pb['upstream'] or ''),
    }


def local_installed_version(entry: dict[str, object] | None) -> tuple[str, str]:
    """Read-only check of locally installed version via `uname -r` or `pacman -Q` (never installs/mutates)."""
    if not entry:
        return '', ''
    if entry.get('catalog_key') == 'linux kernel':
        try:
            rel = os.uname().release
            if rel:
                return 'running_kernel', rel
        except OSError:
            pass
    for pkg in entry.get('local_packages') or ():
        try:
            proc = subprocess.run(
                ['/usr/bin/pacman', '-Q', str(pkg)],
                capture_output=True, text=True, timeout=2.0, check=False,
            )
            if proc.returncode == 0 and proc.stdout.strip():
                parts = proc.stdout.strip().split()
                if len(parts) >= 2:
                    return parts[0], parts[1]
        except OSError:
            break
    return '', ''


def request_for(question):
    gh_ref = re.search(r'https://github\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+(?=\s|$)', question, re.I)
    if gh_ref:
        remainder = fold(question[:gh_ref.start()] + ' ' + question[gh_ref.end():]).strip(' ?!.')
        if re.fullmatch(rf"(?:bunun |deponun )?{_ASK}", remainder) and (repo := _repo(gh_ref[0])):
            return dict(name=repo[1], scope='repository', repository=list(repo))
    gl_ref = re.search(r'https://gitlab\.com/[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+){0,2}(?=\s|$)', question, re.I)
    if gl_ref:
        remainder = fold(question[:gl_ref.start()] + ' ' + question[gl_ref.end():]).strip(' ?!.')
        if re.fullmatch(rf"(?:bunun |deponun )?{_ASK}", remainder) and (gl_path := _gitlab_repo(gl_ref[0])):
            return dict(name=gl_path.rsplit('/', 1)[-1], scope='gitlab_repository', gitlab_path=gl_path)
    value = fold(question).strip(' ?!.')
    value = re.sub(r'^(?:/ara|jarvis)\s+', '', value)
    match = re.fullmatch(
        rf"(?P<name>{_IDENTIFIER_MULTI}?)(?P<possessive>[’']?(?:nin|nun|in|un))?"
        rf"(?P<scope> (?:arch(?: linux)? deposunda|arch(?: linux)? paketinin|linux|masaustu))? {_ASK}",
        value,
    )
    if not match:
        match = re.fullmatch(rf'(?:{_ASK}) (?P<name>{_IDENTIFIER_MULTI})', value)
    if not match:
        return None
    name = (match['name'] or '').strip()
    if not name or name in ('en', 'son', 'guncel', 'hangi', 'bilgisayar', 'benimki', 'kurulu', 'paket') or name.isdecimal():
        return None
    scope = (match.groupdict().get('scope') or '').strip()
    return dict(name=name, scope='arch' if scope.startswith('arch') else 'desktop' if scope else 'upstream')


def plan(question, request=None):
    subject = request or request_for(question)
    if not subject:
        return None
    return dict(route='research', query=subject['name']+' official stable release notes',
                risk='release', time='now', _software_release=subject,
                _deterministic_plan='software_release',
                focus=dict(need='current_fact', dimensions=['Sürüm kanalı ve yayın tarihi']))


def _json(url, read):
    doc = read(url, types=('application/json',), allowed_host=urlsplit(url).hostname)
    if doc.get('partial_read') or urlsplit(doc['url']).hostname != urlsplit(url).hostname:
        raise ValueError('Eksik veya farklı yayıncıdan gelen kayıt.')
    return json.loads(doc['text']), doc.get('retrieved', '')


def _arch_package(name, read):
    url = _ARCH + '/api/v1/packages/search/?' + urlencode({'name': name})
    listing, retrieved = _json(url, read)
    if not isinstance(listing, dict) or listing.get('valid') is not True:
        return None
    packages = [r for r in listing.get('results', ()) if isinstance(r, dict) and r.get('pkgname') == name
                and r.get('repo') in ('core', 'extra', 'multilib') and r.get('arch') in ('x86_64', 'any')]
    if len(packages) != 1:
        return None
    row = packages[0]
    epoch, ver, rel = row.get('epoch'), row.get('pkgver'), row.get('pkgrel')
    if not isinstance(epoch, int) or epoch < 0 or not all(re.fullmatch(r'[a-zA-Z0-9._+~-]{1,70}', str(x or '')) for x in (ver, rel)):
        return None
    return dict(url=f"{_ARCH}/packages/{row['repo']}/{row['arch']}/{name}/", title=f'{name} · Arch Linux',
                version=(f'{epoch}:' if epoch else '') + f'{ver}-{rel}', project=row.get('url', ''),
                modified=row.get('last_update', ''), retrieved=retrieved)


def _repo(url):
    try:
        p = urlsplit(str(url or ''))
        if p.scheme != 'https' or p.netloc.lower() != 'github.com':
            return None
        m = _REPO_PATH.fullmatch(p.path)
        if m and all(x not in ('.', '..') for x in m.groups()):
            return m.groups()
    except ValueError:
        pass
    return None


def _gitlab_repo(url):
    try:
        p = urlsplit(str(url or ''))
        if p.scheme != 'https' or p.netloc.lower() != 'gitlab.com':
            return None
        m = _GITLAB_PATH.fullmatch(p.path)
        if m:
            parts = m[1].split('/')
            if len(parts) >= 2 and all(x not in ('.', '..', '-', 'explore', 'users') for x in parts):
                return m[1]
    except ValueError:
        pass
    return None


def _release_notes_excerpt(body):
    if not isinstance(body, str) or not body.strip():
        return ''
    lines = []
    for raw in body.splitlines():
        clean = re.sub(r'\[([^\]]+)\]\([^)]+\)', r'\1', raw)
        clean = re.sub(r'[#*_`>]+', '', clean).strip(' -•*\t')
        if len(clean) < 18 or clean.lower().startswith(('http', 'full changelog', 'sha256', 'checksum', 'what\'s changed', 'changelog')):
            continue
        lines.append(clean[:140])
        if len(lines) >= 2:
            break
    return '; '.join(lines)


def _parse_gitlab_atom(text, path, retrieved, now):
    try:
        root = ET.fromstring(text)
    except ET.ParseError:
        return None
    ns = '{http://www.w3.org/2005/Atom}'
    best = None
    best_key = None
    for entry in root.findall(f'{ns}entry'):
        raw_title = (entry.findtext(f'{ns}title') or '').strip()
        raw_id = (entry.findtext(f'{ns}id') or '').strip()
        tag_tail = raw_id.rstrip('/').rsplit('/', 1)[-1] if raw_id else ''
        if _UNSTABLE.search(raw_title) or _UNSTABLE.search(tag_tail):
            continue
        if _VERSION.fullmatch(raw_title):
            version = raw_title
        else:
            m = (_VERSION.search(raw_title)
                 or _VERSION.search(raw_title.replace('_', '.'))
                 or _VERSION.search(tag_tail.replace('_', '.')))
            if not m:
                continue
            version = m.group(0)
        date_str = (entry.findtext(f'{ns}updated') or entry.findtext(f'{ns}published') or '').strip()
        if not date_str:
            continue
        try:
            published = datetime.fromisoformat(date_str.replace('Z', '+00:00'))
        except ValueError:
            continue
        if not published.tzinfo or published > now:
            continue
        parts = parse_version_parts(version)
        nums = tuple(parts['numbers'])
        if not nums or int(parts['prerelease_rank']) < 0:
            continue
        link_el = entry.find(f'{ns}link')
        url = (link_el.get('href') if link_el is not None else '') or raw_id or f'{_GITLAB}/{path}/-/releases'
        summary = (entry.findtext(f'{ns}summary') or '').strip()
        cand = dict(url=url, title=f'{path} · {version}', version=version,
                    published=published.isoformat(), retrieved=retrieved,
                    forge='GitLab', notes=_release_notes_excerpt(summary))
        # Pick highest semantic stable version (never let a maintenance backport on an older branch shadow a newer stable release!)
        key = (nums, published)
        if best_key is None or key > best_key:
            best_key = key
            best = cand
    return best


def _latest_gitlab_host(host, path, read, now, *, forge_label='GitLab'):
    """Fetch latest stable release from any official GitLab instance (API v4 JSON first, then Atom feeds)."""
    base = f'https://{host}'
    # 1. Public GitLab v4 Releases API (fast, clean JSON, survives Atom/HTML scraping limits)
    try:
        api_url = f'{base}/api/v4/projects/{quote(path, safe="")}/releases?per_page=12'
        rows, retrieved = _json(api_url, read)
        if isinstance(rows, list):
            best = None
            best_key = None
            for row in rows:
                if not isinstance(row, dict):
                    continue
                tag = str(row.get('tag_name') or row.get('name') or '').strip()
                if not tag or _UNSTABLE.search(tag):
                    continue
                m = _VERSION.search(tag.replace('_', '.'))
                if not m:
                    continue
                ver = m.group(0)
                parts = parse_version_parts(ver)
                nums = tuple(parts['numbers'])
                if not nums or int(parts['prerelease_rank']) < 0:
                    continue
                raw_dt = str(row.get('released_at') or row.get('created_at') or '').strip()
                try:
                    pub = datetime.fromisoformat(raw_dt.replace('Z', '+00:00')) if raw_dt else None
                except ValueError:
                    pub = None
                if pub is None or not pub.tzinfo or pub > now:
                    continue
                links = row.get('_links') if isinstance(row.get('_links'), dict) else {}
                rel_url = str(links.get('self') or f'{base}/{path}/-/releases/{quote(tag, safe="")}')
                cand = dict(
                    url=rel_url,
                    title=f'{path} · {ver}',
                    version=ver,
                    published=pub.isoformat(),
                    retrieved=retrieved,
                    forge=forge_label,
                    notes=_release_notes_excerpt(row.get('description', '')),
                )
                key = (nums, pub)
                if best_key is None or key > best_key:
                    best_key = key
                    best = cand
            if best:
                return best
    except _ERRORS:
        pass
    for feed_url in (f'{base}/{path}/-/releases.atom', f'{base}/{path}/-/tags?format=atom'):
        try:
            doc = read(feed_url, types=('application/atom+xml', 'application/xml', 'text/xml'), allowed_host=host)
        except _ERRORS:
            continue
        if doc.get('partial_read') or urlsplit(doc.get('url', '')).hostname != host:
            continue
        parsed = _parse_gitlab_atom(doc.get('text', ''), path, doc.get('retrieved', ''), now)
        if parsed:
            parsed['forge'] = forge_label
            if parsed.get('url', '').startswith(_GITLAB) and host != 'gitlab.com':
                parsed['url'] = parsed['url'].replace(_GITLAB, base, 1)
            return parsed
    return None


def _latest_github_tags(owner, repo, read, now):
    """Fetch highest stable semantic tag from an official GitHub repository/mirror (robots.txt-respecting)."""
    try:
        rows, retrieved = _json(f'{_FORGE}/repos/{owner}/{repo}/tags?per_page=15', read)
    except _ERRORS:
        return None
    if not isinstance(rows, list):
        return None
    best = None
    best_nums = None
    for row in rows:
        if not isinstance(row, dict):
            continue
        tag = str(row.get('name') or '').strip()
        if not tag or _UNSTABLE.search(tag):
            continue
        m = _VERSION.fullmatch(tag) or _VERSION.search(tag)
        if not m:
            continue
        ver = m.group(0).lstrip('vV')
        parts = parse_version_parts(ver)
        nums = tuple(parts['numbers'])
        if not nums or int(parts['prerelease_rank']) < 0:
            continue
        if best_nums is None or nums > best_nums:
            best_nums = nums
            best = (tag, ver, row)
    if not best:
        return None
    tag, ver, row = best
    pub_iso = ''
    commit = row.get('commit') if isinstance(row.get('commit'), dict) else {}
    commit_url = str(commit.get('url') or '').strip()
    if commit_url.startswith(f'{_FORGE}/repos/{owner}/{repo}/commits/'):
        try:
            cdata, _ = _json(commit_url, read)
            if isinstance(cdata, dict):
                cinfo = cdata.get('commit') if isinstance(cdata.get('commit'), dict) else {}
                raw_dt = str(
                    ((cinfo.get('committer') or {}) if isinstance(cinfo.get('committer'), dict) else {}).get('date')
                    or ((cinfo.get('author') or {}) if isinstance(cinfo.get('author'), dict) else {}).get('date')
                    or ''
                ).strip()
                if raw_dt:
                    dt = datetime.fromisoformat(raw_dt.replace('Z', '+00:00'))
                    if dt.tzinfo and dt <= now:
                        pub_iso = dt.isoformat()
        except _ERRORS:
            pass
    return dict(
        url=f'https://github.com/{owner}/{repo}/tree/{quote(tag, safe="")}',
        title=f'{owner}/{repo} · {ver} (resmî GitHub yansısı)',
        version=ver,
        published=pub_iso,
        retrieved=retrieved,
        forge='GitHub Resmî Yansı',
        notes='',
    )


def _latest_gitlab(path, read, now):
    return _latest_gitlab_host('gitlab.com', path, read, now, forge_label='GitLab')


def _latest_pypi(name, read, now):
    if not re.fullmatch(r'[a-z0-9][a-z0-9._-]{0,60}', name.lower()):
        return None
    data, retrieved = _json(f'{_PYPI}/pypi/{quote(name.lower(), safe="")}/json', read)
    if not isinstance(data, dict):
        return None
    info = data.get('info') if isinstance(data.get('info'), dict) else {}
    version = str(info.get('version') or '').strip()
    if not version or not _VERSION.fullmatch(version) or _UNSTABLE.search(version):
        return None
    releases = data.get('releases') if isinstance(data.get('releases'), dict) else {}
    files = releases.get(version) if isinstance(releases.get(version), list) else []
    pub_iso = ''
    for f in files:
        if isinstance(f, dict) and isinstance(f.get('upload_time_iso_8601'), str):
            try:
                dt = datetime.fromisoformat(f['upload_time_iso_8601'].replace('Z', '+00:00'))
                if dt.tzinfo and dt <= now:
                    pub_iso = dt.isoformat()
                    break
            except ValueError:
                continue
    if not pub_iso:
        return None
    url = str(info.get('release_url') or f'{_PYPI}/project/{quote(name.lower(), safe="")}/{quote(version, safe="")}/')
    return dict(url=url, title=f'{info.get("name") or name} · PyPI {version}', version=version,
                published=pub_iso, retrieved=retrieved, forge='PyPI',
                notes=_release_notes_excerpt(info.get('summary', '')))


def _project_repo(package, read_site):
    home = package.get('project')
    if not home:
        return None
    if repo := _repo(home):
        return ('github', repo)
    if gl := _gitlab_repo(home):
        return ('gitlab', gl)
    doc = read_site(home)
    if doc.get('partial_read') or doc.get('read_error'):
        return None
    name = package['title'].split(' · ', 1)[0]
    gh_choices = set()
    gl_choices = set()
    norm_name = re.sub(r'[^a-z0-9]', '', name.lower())
    for link in doc.get('reference_links', ()):
        if repo := _repo(link.get('url')):
            if re.sub(r'[^a-z0-9]', '', repo[1].lower()) == norm_name:
                gh_choices.add(tuple(part.lower() for part in repo))
        elif gl := _gitlab_repo(link.get('url')):
            if re.sub(r'[^a-z0-9]', '', gl.rsplit('/', 1)[-1].lower()) == norm_name:
                gl_choices.add(gl.lower())
    if len(gh_choices) == 1:
        return ('github', gh_choices.pop())
    if len(gl_choices) == 1:
        return ('gitlab', gl_choices.pop())
    return None


def _latest(repo, read, now):
    identity = '/'.join(quote(part, safe='') for part in repo)
    row, retrieved = _json(f'{_FORGE}/repos/{identity}/releases/latest', read)
    if not isinstance(row, dict) or row.get('draft') is not False or row.get('prerelease') is not False:
        return None
    version = row.get('tag_name')
    if not isinstance(version, str) or not _VERSION.fullmatch(version) or _UNSTABLE.search(version):
        return None
    url = row.get('html_url', '')
    if not isinstance(url, str):
        return None
    p = urlsplit(url)
    if _repo(url) is None or unquote(p.path).casefold() != f'/{identity}/releases/tag/{version}'.casefold():
        return None
    date = row.get('published_at')
    if not isinstance(date, str):
        return None
    published = datetime.fromisoformat(date.replace('Z', '+00:00'))
    if not published.tzinfo or published > now:
        return None
    return dict(url=url, title=f'{identity} · {version}', version=version,
                published=published.isoformat(), retrieved=retrieved,
                forge='GitHub', notes=_release_notes_excerpt(row.get('body', '')))


def parse_mesa_relnotes_index(page: dict) -> dict[str, object] | None:
    """Parse official Mesa release notes index (`https://docs.mesa3d.org/relnotes.html`).

    Never hardcodes any version number. Distinguishes:
    - latest stable release (highest semantic version, excluding rc/alpha/beta/dev),
    - older maintained stable branches (e.g. a newer point release on the previous minor branch),
    - release candidates if listed on the index page.
    """
    if not isinstance(page, dict) or page.get('read_error') or page.get('live_read_failed'):
        return None
    text = str(page.get('text') or '')
    links = page.get('reference_links') or ()

    stable_candidates: list[tuple[tuple[int, ...], str, str]] = []
    rc_candidates: list[tuple[tuple[int, ...], str, str]] = []
    seen: set[str] = set()

    def _consider(ver_raw: str, href: str = '') -> None:
        v = str(ver_raw or '').strip()
        if not v or v in seen:
            return
        seen.add(v)
        parts = parse_version_parts(v)
        nums = tuple(parts['numbers'])
        if len(nums) < 2:
            return
        url = href if href.startswith('https://docs.mesa3d.org/relnotes/') else f'https://docs.mesa3d.org/relnotes/{v}.html'
        if int(parts['prerelease_rank']) < 0 or _UNSTABLE.search(v):
            rc_candidates.append((nums, v, url))
        else:
            stable_candidates.append((nums, v, url))

    for link in links:
        if not isinstance(link, dict):
            continue
        href = str(link.get('url') or '').strip()
        m_href = re.search(r'/relnotes/(\d+\.\d+\.\d+(?:[-.]?(?:rc\d+|dev\d*))?)\.html$', href, re.I)
        if m_href:
            _consider(m_href.group(1), href)
            continue
        lbl = str(link.get('label') or '').strip()
        m_lbl = re.match(r'^(\d+\.\d+\.\d+(?:[-.]?(?:rc\d+|dev\d*))?)\s+release notes', lbl, re.I)
        if m_lbl:
            _consider(m_lbl.group(1), href)

    if not stable_candidates:
        for m in re.finditer(r'\b(\d+\.\d+\.\d+(?:[-.]?rc\d+)?)\s+release notes\b', text, re.I):
            _consider(m.group(1))

    if not stable_candidates:
        return None

    # Highest semantic stable release (never shadowed by a maintenance point release on an older branch!)
    stable_candidates.sort(key=lambda item: item[0], reverse=True)
    top_nums, top_ver, top_url = stable_candidates[0]
    top_branch = top_nums[:2]

    # Collect highest release per older maintained branch (up to 2 recent branches)
    maintained_branches: list[dict[str, str]] = []
    seen_branches = {top_branch}
    for nums, ver, url in stable_candidates[1:]:
        br = nums[:2]
        if br not in seen_branches:
            seen_branches.add(br)
            maintained_branches.append({'branch': f'{br[0]}.{br[1]}', 'version': ver, 'url': url})
            if len(maintained_branches) >= 2:
                break

    rc_candidates.sort(key=lambda item: item[0], reverse=True)
    latest_rc = {'version': rc_candidates[0][1], 'url': rc_candidates[0][2]} if rc_candidates else None

    return {
        'latest_stable': {'version': top_ver, 'url': top_url, 'branch': f'{top_branch[0]}.{top_branch[1]}'},
        'maintained_branches': maintained_branches,
        'latest_rc': latest_rc,
    }


def _parse_mesa_release_detail(page: dict, version: str) -> tuple[str, str]:
    """Extract ISO release date and concise release note from an official Mesa relnotes/<ver>.html page."""
    if not isinstance(page, dict) or page.get('read_error') or page.get('live_read_failed'):
        return '', ''
    blob = f"{page.get('title', '')}\n{page.get('text', '')[:1200]}"
    pub_iso = ''
    m_date = re.search(
        rf'Mesa\s+{re.escape(version)}\s+Release\s+Notes\s*/\s*(\d{{4}}-\d{{2}}-\d{{2}})',
        blob,
        re.I,
    )
    if not m_date:
        m_date = re.search(r'Release\s+Notes\s*/\s*(\d{4}-\d{2}-\d{2})', blob, re.I)
    if m_date:
        pub_iso = f'{m_date.group(1)}T00:00:00+00:00'
    notes = ''
    for line in str(page.get('text') or '').splitlines():
        clean = line.strip()
        if clean.startswith(f'Mesa {version} is ') and len(clean) >= 24:
            notes = clean[:180]
            break
    return pub_iso, notes


def _lookup_catalog_upstream(entry, read, read_site, now):
    """Fetch official upstream release using release_reference or official GitLab forge for cataloged projects."""
    from . import release_reference as rr

    kind = str(entry.get('upstream_kind') or '')
    today = now.astimezone(TZ).date() if now.tzinfo else datetime.now(TURKEY_TZ).date()

    def _read_json_doc(url):
        doc = read(url, types=('application/json',), allowed_host=urlsplit(url).hostname)
        return dict(doc, snippet_only=False, from_llm_context=False, from_publisher_feed=False)

    if kind == 'kde_plasma':
        pages = rr.indexed_release_pages('kde plasma', read_site, _read_json_doc)
        if not pages:
            # Fallback: parse latest stable dir directly from download.kde.org/stable/plasma/ if announcements lag
            idx_page = read_site(rr.PLASMA_INDEX)
            ver = rr.plasma_stable_version(idx_page)
            if ver:
                m_row = re.search(rf'(?m)^\s*\|\s*{re.escape(ver)}/\s*\|\s*({rr.DAY}) ', idx_page.get('text', ''))
                pub = m_row.group(1) if m_row else ''
                return {
                    'url': rr.PLASMA_INDEX,
                    'title': f'KDE Plasma {ver} · download.kde.org',
                    'version': ver,
                    'published': f'{pub}T00:00:00+00:00' if pub else '',
                    'retrieved': idx_page.get('retrieved', ''),
                    'forge': 'KDE Resmi İndirme Dizini',
                    'channel': 'stable',
                    'notes': '',
                }, [idx_page]
            return None, []
        claims = rr.indexed_release_claims('kde plasma', pages, today)
        ver = rr.plasma_stable_version(pages[0])
        detail = pages[-1]
        pub = detail.get('published', '')
        if not pub:
            m_d = re.search(r'(?m)^\s*(?:Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday), (\d{1,2} [A-Za-z]+ \d{4})\s*$', detail.get('text', ''))
            pd = rr._parse_en_date(m_d[1]) if m_d else None
            if pd:
                pub = f'{pd.isoformat()}T00:00:00+00:00'
        if ver:
            return {
                'url': detail.get('url') or rr.PLASMA_ANNOUNCEMENTS,
                'title': detail.get('title') or f'KDE Plasma {ver}',
                'version': ver,
                'published': pub,
                'retrieved': detail.get('retrieved') or pages[0].get('retrieved', ''),
                'forge': 'KDE Resmi Duyuruları',
                'channel': 'stable',
                'notes': claims[0]['text'] if claims else '',
            }, pages
        return None, []

    if kind == 'kernel_org':
        pages = rr.indexed_release_pages('linux kernel', read_site, _read_json_doc)
        if pages:
            rec = rr._kernel_stable_record(pages[0], today)
            if rec:
                ver, day, moniker = rec
                return {
                    'url': rr.KERNEL_INDEX,
                    'title': f'Linux çekirdeği {ver} · kernel.org',
                    'version': ver,
                    'published': f'{day}T00:00:00+00:00',
                    'retrieved': pages[0].get('retrieved', ''),
                    'forge': 'kernel.org',
                    'channel': moniker,
                    'notes': '',
                }, pages
        return None, []

    if kind == 'mozilla_firefox':
        pages = rr.indexed_release_pages('firefox', read_site, _read_json_doc)
        if pages:
            vers = rr.firefox_versions(pages[0])
            ver = vers.get('stable')
            if ver:
                detail = pages[-1]
                return {
                    'url': detail.get('url') or rr.FIREFOX_INDEX,
                    'title': detail.get('title') or f'Firefox {ver} · Mozilla',
                    'version': ver,
                    'published': detail.get('published', ''),
                    'retrieved': pages[0].get('retrieved', ''),
                    'forge': 'Mozilla Product Details',
                    'channel': 'stable',
                    'beta_version': vers.get('beta', ''),
                    'notes': '',
                }, pages
        return None, []

    if kind == 'mesa_relnotes':
        index_url = str(entry.get('official_url') or 'https://docs.mesa3d.org/relnotes.html')
        idx_page = read_site(index_url)
        parsed = parse_mesa_relnotes_index(idx_page)
        if parsed and parsed.get('latest_stable'):
            latest = parsed['latest_stable']
            ver = str(latest['version'])
            det_url = str(latest['url'])
            det_page = read_site(det_url)
            pub_iso, det_notes = _parse_mesa_release_detail(det_page, ver)
            pages = [det_page, idx_page] if (isinstance(det_page, dict) and not det_page.get('read_error')) else [idx_page]
            maintained = parsed.get('maintained_branches') or []
            branch_note = ''
            if maintained:
                b0 = maintained[0]
                branch_note = f"Eski bakım dalı: Mesa {b0['version']} ({b0['branch']}.x)"
            full_notes = '; '.join(x for x in (det_notes, branch_note) if x)
            return {
                'url': det_url if (isinstance(det_page, dict) and not det_page.get('read_error')) else index_url,
                'title': (det_page.get('title') if isinstance(det_page, dict) and det_page.get('title') else f'Mesa {ver} Release Notes · docs.mesa3d.org'),
                'version': ver,
                'published': pub_iso,
                'retrieved': (det_page.get('retrieved') if isinstance(det_page, dict) else '') or idx_page.get('retrieved', ''),
                'forge': 'Mesa Resmî Sürüm Notları (docs.mesa3d.org)',
                'channel': 'stable',
                'maintained_branches': maintained,
                'latest_rc': parsed.get('latest_rc'),
                'notes': full_notes,
            }, pages
        # Graceful fallback to GitLab Atom if docs.mesa3d.org is unreachable
        host = str(entry.get('gitlab_host') or '')
        gl_path = str(entry.get('gitlab_path') or '')
        if host and gl_path:
            rel = _latest_gitlab_host(host, gl_path, read, now, forge_label=host)
            if rel:
                return rel, [rel]
        return None, []

    if kind == 'gitlab_host':
        host = str(entry.get('gitlab_host') or '')
        gl_path = str(entry.get('gitlab_path') or '')
        if host and gl_path:
            rel = _latest_gitlab_host(host, gl_path, read, now, forge_label=host)
            if rel:
                return rel, [rel]
        mirror = entry.get('github_mirror')
        if isinstance(mirror, (tuple, list)) and len(mirror) == 2:
            rel = _latest_github_tags(str(mirror[0]), str(mirror[1]), read, now)
            if rel:
                return rel, [rel]
        return None, []

    if kind == 'cachyos_release':
        notes = rr.cachyos_notes(read_site, today, weekly=False)
        if notes:
            n0 = notes[0]
            return {
                'url': n0.get('url') or rr.CACHYOS_INDEX,
                'title': n0.get('title') or 'CachyOS Resmi Sürüm Duyurusu',
                'version': (n0.get('published') or '')[:10] or n0.get('title', ''),
                'published': n0.get('published', ''),
                'retrieved': n0.get('retrieved', ''),
                'forge': 'cachyos.org',
                'channel': 'release',
                'notes': _release_notes_excerpt(n0.get('text', '')),
            }, notes
        return None, []

    return None, []


def lookup(subject, *, read=read_document, read_site=None, now=None, include_local=False):
    name = subject['name']
    now = now or datetime.now(timezone.utc)
    if subject.get('scope') == 'repository':
        try:
            release = _latest(subject['repository'], read, now)
        except _ERRORS:
            release = None
        return _verified_release(name, release, [release]) if release else None
    if subject.get('scope') == 'gitlab_repository':
        try:
            release = _latest_gitlab(subject['gitlab_path'], read, now)
        except _ERRORS:
            release = None
        return _verified_release(name, release, [release]) if release else None

    if read_site is None:
        def read_site(url):
            return read_page(url, structured_tables=True)

    # General project identity resolution: distinguishes upstream project, component/meta-package, and local installed version
    identity = resolve_project_identity(name)
    arch_query_name = str(identity['arch_package']) if (identity and identity.get('arch_package')) else name
    display_name = str(identity['canonical']) if identity else name
    pkg_kind = str(identity['package_kind']) if identity else 'package'
    local_lookup_entry = identity or ({'local_packages': (arch_query_name,)} if arch_query_name else None)
    local_pkg, local_ver = local_installed_version(local_lookup_entry) if (include_local and local_lookup_entry) else ('', '')

    package = None
    if arch_query_name:
        try:
            package = _arch_package(arch_query_name, read)
        except _ERRORS:
            package = None

    if identity and subject.get('scope') == 'arch':
        if package:
            return dict(
                text=f"Arch Linux’un resmî deposunda **{display_name}** (`{arch_query_name}`, {pkg_kind}) için **{package['version']}** listeleniyor. "
                     "Dağıtım paket sürümü, bilgisayardaki kurulu sürümden ve projenin üst akış kararlı sürümünden farklı olabilir.",
                sources=[package],
                verified=True,
                metadata={
                    'project': display_name, 'arch_package': arch_query_name,
                    'package_kind': pkg_kind, 'arch_version': package['version'],
                    'installed_package': local_pkg, 'installed_version': local_ver,
                },
            )
        return None

    # First check curated official upstream channels for cataloged projects
    if identity and subject.get('scope') != 'arch':
        try:
            up_rel, up_pages = _lookup_catalog_upstream(identity, read, read_site, now)
        except _ERRORS:
            up_rel, up_pages = None, []
        if up_rel:
            srcs = list(up_pages) + ([package] if package else [])
            return _verified_release(
                display_name, up_rel, srcs,
                arch_version=package['version'] if package else '',
                arch_package=arch_query_name if package else '',
                package_kind=pkg_kind,
                installed_version=local_ver,
                installed_package=local_pkg,
            )

    if not package:
        if subject.get('scope') == 'upstream':
            try:
                py_rel = _latest_pypi(name, read, now)
            except _ERRORS:
                py_rel = None
            if py_rel:
                return _verified_release(name, py_rel, [py_rel])
        return None
    if subject['scope'] == 'arch':
        return dict(text=f"Arch Linux’un resmî deposunda **{name} {package['version']}** listeleniyor. "
                         "Bu sürüm, bilgisayardaki kurulu sürümden ve projenin kendi yayın kanalından farklı olabilir.",
                    sources=[package], verified=True)
    try:
        found_repo = _project_repo(package, read_site) if subject['scope'] == 'upstream' else None
        if found_repo and found_repo[0] == 'github':
            release = _latest(found_repo[1], read, now)
        elif found_repo and found_repo[0] == 'gitlab':
            release = _latest_gitlab(found_repo[1], read, now)
        else:
            release = None
    except _ERRORS:
        release = None
    if release:
        return _verified_release(
            display_name, release, [release, package],
            arch_version=package['version'],
            arch_package=arch_query_name,
            package_kind=pkg_kind,
            installed_version=local_ver,
            installed_package=local_pkg,
        )
    distro_ctx = _local_installed_distro_context(local_pkg or arch_query_name or '') if local_ver else {
        'distro_name': _local_distro_name(),
        'pending_update_version': '',
        'pending_update_checked': False,
        'running_version': '',
    }
    local_note = f" Bilgisayarındaki ({distro_ctx['distro_name']}) kurulu paket (`{local_pkg}`): `{local_ver}`." if local_ver else ""
    pend_note = (
        f" Bekleyen {distro_ctx['distro_name']} depo güncellemesi: `{distro_ctx['pending_update_version']}`."
        if distro_ctx.get('pending_update_version')
        else ""
    )
    return dict(
        text=f"Projenin yayımladığı en güncel üst akış kararlı sürümünü doğrulayamadım. "
             f"Arch Linux’un resmî deposunda **{display_name}** (`{arch_query_name}`) için **{package['version']}** listeleniyor.{local_note}{pend_note}",
        sources=[package],
        verified=False,
        metadata={
            'project': display_name, 'arch_package': arch_query_name, 'package_kind': pkg_kind,
            'arch_version': package['version'], 'upstream_version': '',
            'installed_package': local_pkg, 'installed_version': local_ver,
            'distro_name': distro_ctx.get('distro_name', ''),
            'distro_repo_name': distro_ctx.get('distro_repo_name', ''),
            'distro_repo_version': distro_ctx.get('distro_repo_version', ''),
            'pending_update_version': distro_ctx.get('pending_update_version', ''),
            'pending_update_checked': bool(distro_ctx.get('pending_update_checked', False)),
            'running_version': distro_ctx.get('running_version', ''),
            'requires_reboot_on_update': bool(distro_ctx.get('requires_reboot_on_update', False)),
            'requires_service_restart_on_update': bool(distro_ctx.get('requires_service_restart_on_update', False)),
        },
    )


_PENDING_UPDATES_CACHE: tuple[float, dict[str, str], bool] = (0.0, {}, False)


def _local_distro_name() -> str:
    try:
        with open('/etc/os-release', encoding='utf-8', errors='replace') as fh:
            raw = fh.read()
        m = re.search(r'(?m)^PRETTY_NAME="?([^"\n]+)"?', raw)
        if m:
            return m.group(1).strip()
    except OSError:
        pass
    return 'Linux'


def _read_pending_pacman_updates() -> tuple[dict[str, str], bool]:
    """Strictly read-only inspection of pending Arch/CachyOS repo updates (no root, no DB lock mutation)."""
    global _PENDING_UPDATES_CACHE
    import time
    now_m = time.monotonic()
    if now_m - _PENDING_UPDATES_CACHE[0] < 90.0 and _PENDING_UPDATES_CACHE[0] > 0:
        return dict(_PENDING_UPDATES_CACHE[1]), _PENDING_UPDATES_CACHE[2]
    pending: dict[str, str] = {}
    checked = False
    cmds = []
    if os.path.isfile('/usr/bin/checkupdates'):
        cmds.append(['/usr/bin/checkupdates'])
    if os.path.isfile('/usr/bin/pacman'):
        cmds.append(['/usr/bin/pacman', '-Qu'])
    for cmd in cmds:
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=6.0, check=False)
            # checkupdates returns 0 (updates found) or 2 (no updates); pacman -Qu returns 0 or 1 (no updates)
            if proc.returncode in (0, 1, 2):
                checked = True
                for ln in (proc.stdout or '').splitlines():
                    m = re.match(r'^\s*(\S+)\s+\S+\s+->\s+(\S+)', ln)
                    if m:
                        pending[m.group(1).strip()] = m.group(2).strip()
                break
        except (OSError, subprocess.SubprocessError):
            continue
    _PENDING_UPDATES_CACHE = (now_m, dict(pending), checked)
    return pending, checked


def _read_local_repo_package(pkg_name: str) -> tuple[str, str]:
    """Strictly read-only inspection of the configured local Arch/CachyOS repo version via `pacman -Si`."""
    if not pkg_name or not os.path.isfile('/usr/bin/pacman'):
        return '', ''
    try:
        env = dict(os.environ)
        env['LC_ALL'] = 'C'
        proc = subprocess.run(
            ['/usr/bin/pacman', '-Si', pkg_name],
            capture_output=True,
            text=True,
            timeout=3.0,
            env=env,
            check=False,
        )
        if proc.returncode != 0:
            return '', ''
        repo = ''
        ver = ''
        for ln in (proc.stdout or '').splitlines():
            if not repo and ln.startswith('Repository'):
                repo = ln.split(':', 1)[-1].strip()
            elif not ver and ln.startswith('Version'):
                ver = ln.split(':', 1)[-1].strip()
            if repo and ver:
                break
        return repo, ver
    except (OSError, subprocess.SubprocessError):
        return '', ''


def _local_installed_distro_context(pkg_name: str, *, is_kernel: bool = False) -> dict[str, object]:
    """Collect read-only local distro name, repo package availability, pending update, and running version."""
    distro = _local_distro_name()
    pending_map, checked = _read_pending_pacman_updates()
    pend_ver = pending_map.get(pkg_name, '') if pkg_name else ''
    repo_name, repo_ver = _read_local_repo_package(pkg_name) if pkg_name else ('', '')
    running_ver = ''
    if is_kernel:
        try:
            running_ver = os.uname().release
        except OSError:
            running_ver = ''
    elif pkg_name == 'pipewire' and os.path.isfile('/usr/bin/pipewire'):
        try:
            proc = subprocess.run(['/usr/bin/pipewire', '--version'], capture_output=True, text=True, timeout=2.0, check=False)
            if proc.returncode == 0:
                m_pw = re.search(r'(\d+\.\d+(?:\.\d+)?)', proc.stdout or '')
                if m_pw:
                    running_ver = m_pw.group(1)
        except (OSError, subprocess.SubprocessError):
            pass
    return {
        'distro_name': distro,
        'distro_repo_name': repo_name,
        'distro_repo_version': repo_ver,
        'pending_update_version': pend_ver,
        'pending_update_checked': checked,
        'running_version': running_ver,
        'requires_reboot_on_update': bool(is_kernel),
        'requires_service_restart_on_update': bool(pkg_name in ('pipewire', 'plasma-desktop', 'plasma-workspace', 'mesa', 'kwin')),
    }


def _verified_release(
    name,
    release,
    sources,
    *,
    arch_version='',
    arch_package='',
    package_kind='package',
    installed_version='',
    installed_package='',
):
    raw_pub = str(release.get('published') or '').strip()
    date_part = ''
    if raw_pub:
        try:
            published = datetime.fromisoformat(raw_pub.replace('Z', '+00:00')).astimezone(TZ)
            date_part = f" Yayın tarihi Türkiye saatiyle **{published:%d.%m.%Y}**."
        except ValueError:
            date_part = f" Yayın tarihi: **{raw_pub[:10]}**."
    forge = release.get('forge') or 'GitHub'
    channel = release.get('channel') or 'stable'
    text = (
        f"**{name} {release['version']}**, projenin {forge} üzerinde en güncel kararlı (`{channel}`) olarak işaretlediği yayındır."
        f"{date_part}"
    )
    if arch_version:
        pkg_label = f"`{arch_package}` ({package_kind})" if arch_package else "dağıtım paketi"
        text += f" (Arch Linux resmî deposundaki {pkg_label} sürümü: `{arch_version}` — dağıtım paketi üst akış sürümünden farklı olabilir.)"
    comparison_status = ''
    arch_vs_local: dict[str, object] = {}
    is_kernel = ('linux' in fold(name) and ('cekirdek' in fold(name) or 'kernel' in fold(name))) or (installed_package or '').startswith('linux')
    distro_ctx = _local_installed_distro_context(installed_package or arch_package or '', is_kernel=is_kernel) if installed_version else {
        'distro_name': _local_distro_name(),
        'pending_update_version': '',
        'pending_update_checked': False,
        'running_version': '',
    }
    if installed_version:
        cmp_val = compare_versions(installed_version, release['version']) if package_kind != 'distribution' else None
        if arch_version and package_kind != 'distribution':
            arch_vs_local = compare_arch_versions(installed_version, arch_version)
        if cmp_val is None:
            comparison_status = 'not_directly_comparable'
            text += f"\n\n**Yerel kurulu paket ({installed_package or name} · {distro_ctx['distro_name']}):** `{installed_version}` (doğrudan sürüm karşılaştırması için farklı biçim/kanal)."
        else:
            comparison_status = 'up_to_date' if cmp_val == 0 else ('behind_upstream' if cmp_val < 0 else 'ahead_or_custom')
            cmp_tr = (
                'üst akış kararlı sürümle aynı tabanda'
                if cmp_val == 0
                else ('üst akış kararlı sürümün gerisinde' if cmp_val < 0 else 'üst akış kararlı sürümden farklı/özel derleme')
            )
            extra_arch = ''
            if arch_vs_local and arch_vs_local.get('same_upstream'):
                if arch_vs_local.get('epoch_differs') or arch_vs_local.get('pkgrel_a') != arch_vs_local.get('pkgrel_b'):
                    extra_arch = (
                        f" — Arch deposundaki `{arch_version}` paketiyle aynı üst akış sürümündedir; "
                        f"fark dağıtım epoch/paket revizyonundandır (`{installed_version}` vs `{arch_version}`, "
                        "dağıtım epoch değeri üst akış sürümüyle doğrudan karşılaştırılmaz)"
                    )
            pend_note = (
                f" · **Bekleyen {distro_ctx['distro_name']} depo güncellemesi:** `{distro_ctx['pending_update_version']}`"
                if distro_ctx.get('pending_update_version')
                else ""
            )
            run_lbl = 'Çalışan çekirdek' if is_kernel else 'Çalışan sürüm'
            run_note = (
                f" · **{run_lbl}:** `{distro_ctx['running_version']}`"
                if distro_ctx.get('running_version')
                else ""
            )
            text += f"\n\n**Yerel kurulu sürüm ({installed_package or name} · {distro_ctx['distro_name']}):** `{installed_version}` ({cmp_tr}{extra_arch}).{pend_note}{run_note}"
    if release.get('notes') and not release['notes'].startswith(f'{name}'):
        text += f"\n\n**Öne çıkan sürüm notu:** {release['notes']}"
    return dict(
        text=text,
        sources=sources,
        verified=True,
        metadata={
            'project': name,
            'upstream_version': release['version'],
            'upstream_channel': channel,
            'upstream_published': raw_pub,
            'maintained_branches': list(release.get('maintained_branches') or []),
            'latest_rc': release.get('latest_rc'),
            'arch_package': arch_package,
            'package_kind': package_kind,
            'arch_version': arch_version,
            'installed_package': installed_package,
            'installed_version': installed_version,
            'comparison_status': comparison_status,
            'arch_comparison': arch_vs_local,
            'distro_name': distro_ctx.get('distro_name', ''),
            'distro_repo_name': distro_ctx.get('distro_repo_name', ''),
            'distro_repo_version': distro_ctx.get('distro_repo_version', ''),
            'pending_update_version': distro_ctx.get('pending_update_version', ''),
            'pending_update_checked': bool(distro_ctx.get('pending_update_checked', False)),
            'running_version': distro_ctx.get('running_version', ''),
            'requires_reboot_on_update': bool(distro_ctx.get('requires_reboot_on_update', False)),
            'requires_service_restart_on_update': bool(distro_ctx.get('requires_service_restart_on_update', False)),
        },
    )


def followup_answer(question: str, prior_meta: dict | None) -> str | None:
    """Answer contextual Turkish follow-ups ('bende hangi sürüm var', 'benimki güncel mi', 'aradaki fark ne')
    from verified prior software-release metadata without repeating external HTTP calls.
    """
    if not isinstance(prior_meta, dict) or not prior_meta.get('project'):
        return None
    low = ' '.join(fold(question or '').strip(' ?!.').split())
    proj = str(prior_meta.get('project') or '')
    up_ver = str(prior_meta.get('upstream_version') or '')
    arch_ver = str(prior_meta.get('arch_version') or '')
    inst_pkg = str(prior_meta.get('installed_package') or prior_meta.get('arch_package') or proj)
    inst_ver = str(prior_meta.get('installed_version') or '')
    status = str(prior_meta.get('comparison_status') or '')
    arch_cmp = prior_meta.get('arch_comparison') if isinstance(prior_meta.get('arch_comparison'), dict) else {}
    distro_name = str(prior_meta.get('distro_name') or _local_distro_name())
    distro_repo = str(prior_meta.get('distro_repo_name') or '')
    distro_repo_ver = str(prior_meta.get('distro_repo_version') or '')
    pend_ver = str(prior_meta.get('pending_update_version') or '')
    pend_checked = bool(prior_meta.get('pending_update_checked', False))
    running_ver = str(prior_meta.get('running_version') or '')
    req_reboot = bool(prior_meta.get('requires_reboot_on_update', False))
    req_restart = bool(prior_meta.get('requires_service_restart_on_update', False))

    if re.fullmatch(r'(?:bende\s+var\s+mi|kurulu\s+mu|bende\s+kurulu\s+mu|yuklu\s+mu)', low):
        if inst_ver:
            return f"Evet, **{distro_name}** sisteminde **{proj}** kurulu (`{inst_pkg}` · `{inst_ver}`)."
        return f"Hayır, sisteminde `{inst_pkg}` paketi kurulu görünmüyor."

    if re.fullmatch(r'(?:bende|sistemimde|bilgisayarimda)\s+(?:hangi|kac|ne)\s+surum(?:u)?\s+var', low):
        if inst_ver:
            run_note = f" (Şu an çalışan çekirdek: `{running_ver}`.)" if running_ver else ""
            return f"Sisteminde ({distro_name}) kurulu **{proj}** paketi (`{inst_pkg}`): **`{inst_ver}`**.{run_note}"
        return f"Sisteminde kurulu **{proj}** sürümü tespit edilemedi (paket kurulu olmayabilir)."

    if re.fullmatch(r'(?:benimki|bendeki|kurulu\s+olan)\s+guncel\s+mi', low):
        if not inst_ver:
            return f"Sisteminde kurulu **{proj}** sürümü bulunamadığı için güncellik karşılaştırması yapılamadı."
        if pend_ver:
            return (
                f"Hayır: **{distro_name}** depolarında `{inst_pkg}` için bekleyen bir paket güncellemesi var "
                f"(`{inst_ver}` → **`{pend_ver}`**; aynı üst akış sürümünde bile güvenlik yaması veya dağıtım derleme revizyonu olabilir)."
            )
        if not up_ver:
            return f"Kurulu sürümün `{inst_ver}`, ancak üst akış kararlı sürümü doğrulanamadığı için kesin güncellik kararı verilemedi."
        if status == 'up_to_date':
            repo_note = (
                f" Yerel {distro_name} depolarında bu paket için bekleyen güncelleme görünmüyor."
                if pend_checked else f" (Not: Yerel {distro_name} depolarında bekleyen güvenlik/revizyon yaması olup olmadığı ayrıca paket denetimiyle teyit edilmelidir.)"
            )
            return (
                f"Evet, kurulu **{proj}** paketin (`{inst_ver}`) en güncel üst akış kararlı sürümle (**`{up_ver}`**) aynı tabanda."
                + (f" (Arch deposundaki paket: `{arch_ver}`.)" if arch_ver else "")
                + repo_note
            ).strip()
        if status == 'behind_upstream':
            return f"Hayır, kurulu **{proj}** paketin (`{inst_ver}`) üst akış kararlı sürümün (**`{up_ver}`**) gerisinde."
        return f"Kurulu **{proj}** paketin (`{inst_ver}`) ile üst akış sürümü (`{up_ver}`) farklı biçim/kanalda olduğu için doğrudan eşitlenemedi."

    if re.fullmatch(r'(?:aradaki|aralarindaki)\s+fark\s+ne(?:dir)?', low):
        parts = [f"**{proj}** sürüm ayrımı:"]
        if up_ver:
            parts.append(f"• **Üst akış kararlı sürüm:** `{up_ver}`")
        if arch_ver:
            parts.append(f"• **Arch Linux resmî deposu:** `{arch_ver}`")
        if inst_ver:
            parts.append(f"• **Bilgisayarındaki kurulu paket (`{inst_pkg}` · {distro_name}):** `{inst_ver}`")
        if pend_ver:
            parts.append(f"• **Bekleyen {distro_name} depo güncellemesi:** `{pend_ver}`")
        if running_ver:
            parts.append(f"• **Şu an çalışan sürüm:** `{running_ver}`")
        if arch_cmp and arch_cmp.get('same_upstream'):
            parts.append(
                f"• **Farkın anlamı:** Üst akış `{up_ver or arch_cmp.get('upstream_a')}` tabanı aynıdır. "
                f"Başındaki `{arch_cmp.get('epoch_a')}:` / `{arch_cmp.get('epoch_b')}:` dağıtım epoch'udur "
                f"(ör. {distro_name} derlemesi ile Arch Extra paket önceliği), sondaki `-{arch_cmp.get('pkgrel_a')}` / `-{arch_cmp.get('pkgrel_b')}` ise paketleme/yama revizyonudur."
            )
        elif inst_ver and up_ver and status == 'behind_upstream':
            parts.append(f"• **Farkın anlamı:** Kurulu `{inst_ver}` sürümü üst akış `{up_ver}` sürümünden daha eskidir.")
        return "\n".join(parts)

    if re.fullmatch(
        r'(?:guncellemem|guncelleme\s+yapmam)\s+(?:gerekiyor\s+mu|gerek\s+var\s+mi|lazim\s+mi|sart\s+mi)|'
        r'(?:guncellemeye\s+gerek\s+var\s+mi|guncellemeli\s+miyim|guncellemem\s+lazim\s+mi|'
        r'(?:simdi\s+)?guncelleyebilir\s+miyim|depoda\s+var\s+mi|depoya\s+dusmus\s+mu|cachyos\s+deposunda\s+var\s+mi)',
        low,
    ):
        if not inst_ver:
            if re.search(r'\b(?:depoda|depoya|cachyos\s+deposunda)\b', low):
                repo_ver_eff = distro_repo_ver or arch_ver
                if not repo_ver_eff:
                    repo_lbl, repo_ver_eff = _read_local_repo_package(inst_pkg)
                    distro_repo = distro_repo or repo_lbl
                if repo_ver_eff:
                    cmp_repo = compare_versions(repo_ver_eff, up_ver) if up_ver else None
                    repo_src = f"**{distro_name}** `{distro_repo}` deposunda" if distro_repo else "Arch/dağıtım deposunda"
                    if cmp_repo == 0:
                        return (
                            f"Evet, {repo_src} **{proj}** (`{inst_pkg}`) için **`{repo_ver_eff}`** mevcut "
                            f"(üst akış `{up_ver}` ile aynı tabanda). Paket bilgisayarında şu an kurulu değil; hiçbir sistem değişikliği yapılmadı."
                        )
                    if cmp_repo is not None and cmp_repo < 0:
                        return (
                            f"Henüz değil: üst akışta **{proj} `{up_ver}`** yayımlanmış olsa da {repo_src} şu an **`{repo_ver_eff}`** bulunuyor "
                            "(paket bilgisayarında kurulu değil). Herhangi bir sistem değişikliği yapılmadı."
                        )
                    return (
                        f"{repo_src} **{proj}** (`{inst_pkg}`) için **`{repo_ver_eff}`** listeleniyor "
                        "(paket bilgisayarında kurulu değil). Herhangi bir sistem değişikliği yapılmadı."
                    )
            return f"Sisteminde kurulu **{proj}** sürümü tespit edilemediği için güncelleme gerekip gerekmediğini kesin söyleyemem."
        restart_note = (
            " Güncelleme sonrası yeni çekirdeğin etkinleşmesi için **yeniden başlatma (reboot)** gerekir."
            if req_reboot
            else (
                " Güncelleme sonrası ilgili kullanıcı/masaüstü servisinin veya oturumun yeniden başlatılması önerilir."
                if req_restart
                else ""
            )
        )
        if pend_ver:
            repo_tag = f" (`{distro_repo}` deposu)" if distro_repo else ""
            return (
                f"Evet, yerel **{distro_name}** depolarında{repo_tag} `{inst_pkg}` için hazır bir paket güncellemesi var "
                f"(`{inst_ver}` → **`{pend_ver}`**). Üst akış sürüm numarası aynı olsa bile dağıtım revizyonları güvenlik yaması veya derleme düzeltmesi içerebilir. "
                f"Arch/CachyOS tabanlı sistemlerde tek paketi kısmi yükseltmeyle (`pacman -Sy <paket>`) değil, tam sistem güncellemesiyle (`pacman -Syu`) almak gerekir.{restart_note} "
                "Herhangi bir sistem değişikliği yapılmadı."
            )
        if running_ver and inst_ver and req_reboot and not running_ver.startswith(inst_ver.split('-')[0].split(':')[-1]):
            return (
                f"Kurulu paket (`{inst_ver}`) ile şu an çalışan çekirdek (`{running_ver}`) farklı görünüyor; "
                "kurulu sürümün etkinleşmesi için yeniden başlatma (reboot) gerekebilir. Herhangi bir sistem değişikliği yapılmadı."
            )
        if status == 'up_to_date':
            distro_check_note = (
                f" Ayrıca yerel **{distro_name}** depolarında{f' (`{distro_repo}`)' if distro_repo else ''} `{inst_pkg}` için bekleyen bir paket/güvenlik güncellemesi görünmüyor."
                if pend_checked
                else f" Ancak yerel **{distro_name}** depolarında bekleyen güvenlik yaması veya paket revizyonu olup olmadığını kesinleştirmek için salt okunur depo kontrolü (`checkupdates`) gerekir."
            )
            extra = (
                f" (Arch deposundaki `{arch_ver}` paketiyle aynı `{up_ver}` tabanında; epoch/revizyon farkı dağıtım paketlemesinden gelir.)"
                if arch_ver and arch_cmp and arch_cmp.get('same_upstream')
                else ""
            )
            return (
                f"Hayır, şu an **{proj}** için acil bir güncelleme görünmüyor: sistemindeki `{inst_ver}` paketi en güncel kararlı üst akış sürümüyle (**`{up_ver}`**) aynı tabanda.{extra}{distro_check_note} "
                "Herhangi bir sistem değişikliği yapılmadı."
            )
        if status == 'behind_upstream':
            repo_detail = (
                f"yerel **{distro_name}** `{distro_repo}` deposunda şu an `{distro_repo_ver}` mevcut"
                if (distro_repo and distro_repo_ver)
                else (f"Arch resmî deposunda şu an `{arch_ver}` mevcut" if arch_ver else f"yerel **{distro_name}** depolarında yeni sürüm henüz listelenmiyor")
            )
            if pend_checked and not pend_ver:
                return (
                    f"Şu an hemen kurabileceğin bir yerel dağıtım güncellemesi yok: üst akışta **{proj} `{up_ver}`** yayımlanmış olsa da "
                    f"{repo_detail} ve `{inst_pkg}` (`{inst_ver}`) için bekleyen paket güncellemesi görünmüyor. "
                    "Arch/CachyOS tabanlı sistemlerde desteklenmeyen kısmi yükseltme önerilmez; paket dağıtım depolarına düştüğünde tam sistem güncellemesiyle (`pacman -Syu`) alman en güvenlisidir."
                    f"{restart_note} Herhangi bir sistem değişikliği yapılmadı."
                )
            repo_note = f" (Arch deposunda `{arch_ver}` mevcut.)" if arch_ver else ""
            arch_newer = bool(arch_ver and inst_ver and (compare_versions(arch_ver, inst_ver) or 0) > 0)
            lead = "Evet, üst akışta" if arch_newer else "Üst akışta"
            return (
                f"{lead} **{proj} `{up_ver}`** yayımlanmış ve kurulu sürümün (`{inst_ver}`) bunun gerisinde.{repo_note} "
                f"Ancak yeni üst akış sürümünün çıkması **{distro_name}** deposunda hemen hazır olduğu anlamına gelmez; yerel depo durumunu kontrol edip paket düştüğünde tam sistem güncellemesi yapmalısın (kısmi yükseltme önerilmez). "
                "Herhangi bir sistem değişikliği yapılmadı."
            )
        if not up_ver and pend_checked and not pend_ver:
            arch_note = f" (Arch deposu: `{arch_ver}`.)" if arch_ver else ""
            return (
                f"Şu an **{distro_name}** depolarında `{inst_pkg}` (`{inst_ver}`) için bekleyen bir paket güncellemesi görünmüyor.{arch_note} "
                "Ancak üst akış kararlı sürümü doğrulanamadığı için üst akışla fark kesinleştirilemedi. Herhangi bir sistem değişikliği yapılmadı."
            )
        return (
            f"Kurulu **{proj}** sürümün (`{inst_ver}`) ile üst akış sürümü (`{up_ver or 'doğrulanamadı'}`) doğrudan aynı kanalda/biçimde eşleştirilemedi; "
            f"**{distro_name}** depolarındaki bekleyen paket güncellemelerini salt okunur denetleyebiliriz."
        )

    return None
