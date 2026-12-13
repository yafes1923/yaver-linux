"""Plan and evidence rules for comparisons in the existing research pipeline."""

import re
from datetime import datetime, timedelta
from urllib.parse import urlsplit

from .relevance import fold, relevance_score
from ..time_format import TURKEY_TZ

PROOF_TYPES = (
    'benchmark', 'study', 'audit', 'review', 'official', 'project',
    'community', 'sponsored', 'marketing', 'unknown',
)
INDEPENDENT_TYPES = {'benchmark', 'study', 'audit', 'review'}
REQUIREMENTS = {'document', 'official', 'independent', 'measurement', 'current'}
PRIORITIES = ('requested', 'key', 'additional')
_HOST = re.compile(r'(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z]{2,24}')
_METHOD = re.compile(
    r'\b(?:methodolog\w*|test (?:setup|conditions?|bed)|testbed|'
    r'(?:same|identical) (?:\d+\s+)?(?:hardware|workload|tabs?|sites?|websites?|prompts?|machine|system)|'
    r'private working set|memory footprint|reproducible|controlled|harness|protocol|'
    r'benchmark\w*|measured|independent (?:audit|security|assessment|benchmark)|security audit|'
    r'cryptographic audit|test kosullari|olcum yontemi)\b'
)
_QUANT = re.compile(
    r'(?<![\w.,])\d+(?:[.,]\d+)*\s*(?:[kmgt]i?b(?:/s)?|mbps|gbps|[kmgt]?hz|[numµμ]?s|fps|mah|kwh|wh|[km]?w|%)(?![\w/])',
    re.I,
)
_PROMO = re.compile(r'\b(?:sponsored|advertorial|affiliate links?|sponsorlu)\b')
_FIRSTHAND = re.compile(
    r'\b(?:(?:i|we) (?:tested|measured|benchmarked|opened|ran|repeated)|'
    r'(?:my|our) (?:test|measurements?|benchmark|evaluation)|'
    r'(?:we report|we evaluate|we present) (?:the |our )?(?:results|evaluations?|benchmarks?)|'
    r'(?:evaluation artifacts?|raw results|reproduction instructions|reproduction scripts))\b'
    r'|\b(?:'
    r'(?:kendi testimiz|olctuk|test ettik|test ettim))\b'
)
_VERSION_METHOD = re.compile(r'\b(?:versions? tested|tested versions?|model versions?|tested builds?|test edilen surum\w*)\b')
_LEADERBOARD = re.compile(r'\b(?:leaderboard|scoreboard|test results)\b')
_RUN_DETAILS = re.compile(r'\b(?:\d+ tasks|harness|avg cost|pass@\d+|configurations|confidence interval)\b')
_RETELLING = re.compile(
    r'\b(?:a recent independent (?:benchmark|test|study)|an independent [\w ]{1,25} test|'
    r'according to (?:a|an) (?:recent )?(?:independent )?(?:benchmark|test|study)|'
    r'the reported results|the original test setup|reported by|aktardigi|ozetledigi)\b'
)
_DOC = re.compile(r'\b(?:manual|documentation|handbook|privacy policy|whitepaper|'
                  r'user guide|support|help center|kilavuz|belgeleme)\b')
_PRERELEASE_DOC = re.compile(
    r'(?i)(?:^|[/\-._\s])(?:alpha|beta|nightly|canary|snapshot|preview|pre-release|dev\d*|rc\d+)\b'
    r'|\d+(?:\.\d+)+[.-]?(?:a|b|rc|dev)\d+'
    r'|\b(?:preliminary (?:information|notes|documentation)|development (?:branch|documentation))\b'
)
_STABLE_DOC_PATH = re.compile(r'(?i)/(?:stable|current)(?:/|$)')
_ARCHIVED_DOC_PATH = re.compile(r'(?i)/(?:en|tr|docs?)/v?0\.\d+(?:\.\d+)?(?:/|$)')
_NON_OFFICIAL_TERMS = re.compile(r'\b(?:independent|third[- ]party|audits?|white\s*papers?)\b', re.I)
_REFERENCE = re.compile(r'\b(?:\w*bench\w*|leaderboard\w*|methodology|evaluation|assessment|audit\w*|advisory|advisories|release notes|results|olcum|denetim)\b')
_COMMUNITY_SUBDOMAINS = {'community', 'forum', 'forums', 'discuss'}
_BRAND_STOP = {'the', 'and', 'for', 'app', 'pro', 'web', 'new', 'top', 'net', 'org', 'com', 'dev', 'use', 'get', 'try', 'best', 'free', 'open', 'code', 'tech', 'blog', 'news', 'docs', 'info', 'help', 'labs', 'data', 'test', 'tests', 'guide', 'review', 'compare', 'bench', 'benchmark'}
_HOST_SUFFIX = re.compile(r'(?:browser|browsers|app|apps|cloud|labs|lab|tech|soft|software|studio|hq|ai|io|os|db|llm|mail|chat|vpn)$')


_KNOWN_OFFICIAL_SITES = {
    'cachyos': 'cachyos.org',
    'fedora': 'fedoraproject.org',
    'fedora workstation': 'fedoraproject.org',
    'arch': 'archlinux.org',
    'arch linux': 'archlinux.org',
    'ubuntu': 'ubuntu.com',
    'debian': 'debian.org',
    'opensuse': 'opensuse.org',
    'nixos': 'nixos.org',
    'nobara': 'nobaraproject.org',
    'bazzite': 'bazzite.gg',
    'linux mint': 'linuxmint.com',
    'manjaro': 'manjaro.org',
    'endeavouros': 'endeavouros.com',
    'restic': 'restic.net',
    'borg': 'borgbackup.readthedocs.io',
    'borgbackup': 'borgbackup.readthedocs.io',
    'firefox': 'mozilla.org',
    'brave': 'brave.com',
    'kde': 'kde.org',
    'kde plasma': 'kde.org',
    'gnome': 'gnome.org',
    'pipewire': 'pipewire.org',
    'pulseaudio': 'freedesktop.org',
    'wayland': 'wayland.freedesktop.org',
    'systemd': 'systemd.io',
    'btrfs': 'btrfs.readthedocs.io',
    'zfs': 'openzfs.org',
    'podman': 'podman.io',
    'docker': 'docs.docker.com',
    'postgresql': 'postgresql.org',
    'sqlite': 'sqlite.org',
    'rust': 'rust-lang.org',
    'python': 'python.org',
    'neovim': 'neovim.io',
    'wireguard': 'wireguard.com',
    'tailscale': 'tailscale.com',
    'amd': 'amd.com',
    'intel': 'intel.com',
    'nvidia': 'nvidia.com',
    'steam': 'store.steampowered.com',
    'thunderbird': 'thunderbird.net',
    'libreoffice': 'libreoffice.org',
    'blender': 'blender.org',
    'godot': 'godotengine.org',
    'kdenlive': 'kdenlive.org',
    'shotcut': 'shotcut.org',
    'davinci resolve': 'blackmagicdesign.com',
}


def resolve_official_sites(contract):
    """Fill missing official_sites slots for well-known projects without overriding model-supplied sites."""
    if not isinstance(contract, dict):
        return []
    options = contract.get('options') or ()
    existing = list(contract.get('official_sites') or [''] * len(options))
    while len(existing) < len(options):
        existing.append('')
    out = []
    for opt, site in zip(options, existing):
        if site:
            out.append(site)
            continue
        key = fold(opt).strip()
        resolved = _KNOWN_OFFICIAL_SITES.get(key, '')
        if not resolved:
            for k, v in _KNOWN_OFFICIAL_SITES.items():
                if k in key.split():
                    resolved = v
                    break
        out.append(resolved)
    return out


def is_pdf_url(url):
    path = (urlsplit(str(url or '')).path or '').lower()
    return path.endswith('.pdf') or '/pdf/' in path


def _host_brand_stem(host):
    labels = [part for part in (host or '').lower().split('.') if part]
    if len(labels) < 2:
        return ''
    # Use the registrable domain label (handle common two-part public suffixes).
    second_level = {'co', 'com', 'org', 'net', 'gov', 'edu', 'ac'}
    label = labels[-3] if len(labels) >= 3 and len(labels[-1]) == 2 and labels[-2] in second_level else labels[-2]
    stem = _HOST_SUFFIX.sub('', label)
    if len(stem) >= 4 and stem not in _BRAND_STOP and stem.isalpha():
        return stem
    return ''


def is_vendor_source(url, text, contract):
    """Detect official, option-affiliated, or competing-vendor self-benchmark sources."""
    host = (urlsplit(str(url or '')).hostname or '').lower().removeprefix('www.')
    if not host:
        return False
    sites = contract.get('official_sites', ())
    if any(_matches_official_site(host, site) for site in sites if site):
        return True
    host_labels = set(host.split('.'))
    option_tokens = {
        tok for opt in contract.get('options', ())
        for tok in re.findall(r'[a-z0-9]{3,}', fold(opt))
        if tok not in _BRAND_STOP
    }
    if host_labels & option_tokens:
        return True
    if any(label.startswith(tok) and len(label) > len(tok) + 2 for label in host_labels for tok in option_tokens if len(tok) >= 4):
        return True
    stem = _host_brand_stem(host)
    if stem and text:
        folded = fold(str(text)[:8000])
        if re.search(
            r'(?:\b(?:in|tested|comparing|between)\s+(?:[\w.-]+,\s*){0,4}' + re.escape(stem) + r'\b'
            r'|\|\s*(?:\d+\s*\|\s*)?' + re.escape(stem) + r'\b\s*\|'
            r'|\b' + re.escape(stem) + r'\s+(?:browser|app|model|editor|client)\s+(?:logo|download|benchmark)\b)',
            folded,
        ):
            return True
    return False


def _freshness_tier(published, now=None):
    raw = str(published or '').strip()
    if not re.match(r'^\d{4}-\d{2}-\d{2}', raw):
        return 0
    try:
        dt = datetime.fromisoformat(raw.replace('Z', '+00:00'))
    except ValueError:
        return 0
    now = now or datetime.now(TURKEY_TZ)
    dt = dt.replace(tzinfo=now.tzinfo) if dt.tzinfo is None else dt.astimezone(now.tzinfo)
    if dt > now:
        return 0
    age = now - dt
    if age <= timedelta(days=90):
        return 2
    if age <= timedelta(days=180):
        return 1
    return 0


def _matches_official_site(host, site):
    if not host or not site:
        return False
    if community_host(host):
        return False
    return host == site or host.endswith('.' + site)


def community_host(host):
    return bool(set(host.split('.')[:-2]) & _COMMUNITY_SUBDOMAINS)


_UNSAFE_TERMS = re.compile(
    r'(?i)(?:https?://|file://|ftp://|javascript:|\b(?:site|inurl|intitle|filetype|ext|cache):|[`$<>{}|\\=])'
)


def _normalize_terms(raw_terms, safe_query):
    """Normalize harmless punctuation/length in model search terms while rejecting unsafe syntax."""
    terms = safe_query(raw_terms)
    if _UNSAFE_TERMS.search(terms):
        raise ValueError('comparison_terms_invalid')
    terms = terms.translate(str.maketrans('‐‑–—’‘', "----''"))
    # Replace harmless grouping/list punctuation with spaces; keep pass@1, v3.1, C++, FPS/W intact.
    terms = re.sub(r'[,()\[\]:;]+', ' ', terms)
    terms = ' '.join(terms.split())
    if len(terms) > 100:
        cut = terms[:100].rsplit(' ', 1)[0].strip()
        terms = cut if len(cut) >= 12 else terms[:100].strip()
    plain_terms = re.sub(r'(?<=\w)@(?=(?:\d+|k)\b)|(?<=\d)\.(?=\d)', '', terms)
    if not terms or len(terms) > 100 or not re.fullmatch(r"[\w +'&/%-]+", plain_terms):
        raise ValueError('comparison_terms_invalid')
    return terms


def fallback_plan(raw_value, dimensions, query, risk, safe_query):
    """Build a safe, bounded fallback comparison plan when model JSON has non-security structural errors."""
    raw = raw_value if isinstance(raw_value, dict) else {}
    opts = []
    if isinstance(raw.get('options'), list):
        for o in raw['options'][:6]:
            if isinstance(o, str) and o.strip():
                try:
                    cleaned = safe_query(o)[:80]
                    if cleaned and fold(cleaned) not in {fold(x) for x in opts}:
                        opts.append(cleaned)
                except ValueError:
                    pass
    if len(opts) < 2:
        # Extract explicit X vs Y / X mi Y mi options from query if available.
        m = re.search(r'\b([A-Za-z0-9ÇĞİÖŞÜçğıöşü.+-]{2,30})\s+(?:vs\.?|versus|mi|mı|mu|mü)\s+([A-Za-z0-9ÇĞİÖŞÜçğıöşü.+-]{2,30})\b', str(query or ''), re.I)
        if m and fold(m[1]) != fold(m[2]):
            opts = [m[1].strip(), m[2].strip()]
    open_set = bool(raw.get('open_set', False)) if isinstance(raw.get('open_set'), bool) else False
    if len(opts) < 2:
        opts = ['Seçenek 1', 'Seçenek 2']
        open_set = True
    try:
        objective = safe_query(raw.get('objective')) if raw.get('objective') else safe_query(query)[:120]
    except ValueError:
        objective = 'Karşılaştırma değerlendirmesi'
    language = raw.get('language') if raw.get('language') in ('auto', 'en', 'tr') else 'auto'
    req_default = ['official', 'independent'] if risk == 'security' else ['measurement', 'independent']
    criteria_out = []
    for i, dim in enumerate(dimensions):
        try:
            terms = _normalize_terms(dim, safe_query)
        except ValueError:
            terms = ''
        criteria_out.append(dict(
            priority='requested' if i == 0 else 'key',
            requires=list(req_default),
            supplement='',
            **({'terms': terms} if terms else {}),
        ))
    result = dict(options=opts, objective=objective, open_set=open_set, criteria=criteria_out, language=language)
    sites = raw.get('official_sites')
    if isinstance(sites, list) and len(sites) == len(opts):
        clean_sites = [s.lower() if isinstance(s, str) and s and len(s) <= 100 and _HOST.fullmatch(s.lower()) else '' for s in sites]
        result['official_sites'] = clean_sites
    return result


def option_coverage(plan, pages):
    """Count readable official and independent evidence per comparison option."""
    contract = (plan or {}).get('comparison') or {}
    options = contract.get('options', ())
    sites = contract.get('official_sites', ())
    usable = [p for p in pages if not p.get('live_read_failed') and not p.get('read_error') and not disqualified_source(p, plan)]
    out = {}
    for idx, opt in enumerate(options):
        site = sites[idx] if idx < len(sites) else ''
        opt_fold = fold(opt)
        opt_words = [w for w in re.findall(r'[a-z0-9]{2,}', opt_fold) if w not in _BRAND_STOP]
        official_n = 0
        indep_n = 0
        urls = []
        for p in usable:
            host = (urlsplit(p.get('url', '')).hostname or '').lower().removeprefix('www.')
            blob = fold(' '.join(str(p.get(k, '')) for k in ('title', 'text')))
            is_off = bool(site and _matches_official_site(host, site))
            mentioned = is_off or bool(opt_fold and re.search(r'(?<!\w)' + re.escape(opt_fold) + r'(?!\w)', blob))
            if not mentioned and opt_words:
                mentioned = all(re.search(r'(?<!\w)' + re.escape(w) + r'(?!\w)', blob) for w in opt_words[:2])
            if not mentioned:
                continue
            urls.append(p.get('url', ''))
            if is_off:
                official_n += 1
            elif not is_vendor_source(p.get('url', ''), p.get('text', ''), contract):
                indep_n += 1
        out[opt] = {'total': len(urls), 'official': official_n, 'independent': indep_n, 'urls': urls}
    return out


def parse_plan(value, dimensions, safe_query):
    if not isinstance(value, dict):
        raise ValueError('comparison_plan_missing')
    options = value.get('options')
    criteria = value.get('criteria')
    if (not isinstance(options, list) or not 2 <= len(options) <= 6
            or not isinstance(criteria, list) or len(criteria) != len(dimensions)):
        raise ValueError('comparison_plan_invalid')
    options = [safe_query(option) for option in options]
    if any(len(option) > 80 for option in options) or len({fold(o) for o in options}) != len(options):
        raise ValueError('comparison_options_invalid')
    # An open ranking can name representative candidates, but may not claim
    # coverage of the entire market.
    open_set = value.get('open_set', False)
    if type(open_set) is not bool:
        raise ValueError('comparison_options_invalid')
    objective = safe_query(value.get('objective'))
    criteria_out = []
    for row in criteria:
        if not isinstance(row, dict) or row.get('priority') not in PRIORITIES:
            raise ValueError('comparison_criterion_invalid')
        requirements = row.get('requires')
        if (not isinstance(requirements, list) or not requirements or
                any(not isinstance(r, str) or r not in REQUIREMENTS for r in requirements)):
            raise ValueError('comparison_requirement_invalid')
        supplement = safe_query(row['supplement']) if row.get('supplement') else ''
        item=dict(priority=row['priority'], requires=list(dict.fromkeys(requirements)), supplement=supplement)
        if row.get('terms'):
            item['terms']=_normalize_terms(row['terms'], safe_query)
        criteria_out.append(item)
    if not any(row['priority'] != 'additional' for row in criteria_out):
        raise ValueError('comparison_priority_missing')
    language = value.get('language', 'auto')
    if language not in ('auto', 'en', 'tr'):
        raise ValueError('comparison_language_invalid')
    result=dict(options=options, objective=objective, open_set=open_set, criteria=criteria_out, language=language)
    sites=value.get('official_sites')
    if sites is not None:
        if (not isinstance(sites,list) or len(sites)!=len(options)
                or any(not isinstance(site,str) or (site and (len(site)>100 or not _HOST.fullmatch(site.lower()))) for site in sites)):
            raise ValueError('comparison_sites_invalid')
        result['official_sites']=[site.lower() for site in sites]
    return result


def is_prerelease_doc(page, plan=None):
    """True when a page URL or title explicitly denotes preliminary/beta/dev docs and user did not ask for prerelease."""
    if not isinstance(page, dict):
        return False
    q_fold = fold(str((plan or {}).get('user_query') or (plan or {}).get('query') or ''))
    if re.search(r'\b(?:beta|alpha|rc\d*|nightly|canary|dev|preview|on\s*surum)\b', q_fold):
        return False
    parsed = urlsplit(str(page.get('url') or ''))
    path_and_title = (parsed.path or '') + ' ' + str(page.get('title') or '')
    return bool(_PRERELEASE_DOC.search(path_and_title))


def _primary_query(contract, criterion, indices):
    sites=contract.get('official_sites',[])
    if not criterion.get('terms') or not sites or any(not sites[i] or community_host(sites[i]) for i in indices):
        return ''
    if contract.get('language')=='tr' and not all(sites[i].endswith('.tr') for i in indices):
        return ''
    terms=' '.join(_NON_OFFICIAL_TERMS.sub(' ', criterion['terms']).split()) or criterion['terms']
    operators=' OR '.join('site:'+site for site in dict.fromkeys(sites[i] for i in indices))
    query=f"{terms} ({operators})"
    return query if len(query)<=300 else ''


def initial_query(plan):
    contract=plan.get('comparison')
    if contract:
        criteria = contract['criteria']
        primary = min(criteria, key=lambda c: PRIORITIES.index(c['priority']))
        if 'independent' in primary['requires'] and 'measurement' not in primary['requires']:
            technical = [c for c in criteria if c['priority'] != 'additional'
                         and 'official' in c['requires'] and not {'measurement', 'independent', 'current'} & set(c['requires'])]
            if technical:
                primary = min(technical, key=lambda c: PRIORITIES.index(c['priority']))
        requirements=set(primary['requires'])
        if 'official' in requirements and 'measurement' not in requirements:
            return _primary_query(contract,primary,range(len(contract['options']))) or plan['query']
    return plan['query']


def single_measurement(plan):
    """The fast path is only for a closed comparison with one core measurement."""
    contract=plan.get('comparison')
    if not contract or contract.get('open_set') or plan.get('risk') not in ('general','models'):
        return None
    required=[(index,criterion) for index,criterion in enumerate(contract['criteria'])
              if criterion['priority']!='additional']
    if len(required)!=1:
        return None
    index,criterion=required[0]
    requirements=set(criterion['requires'])
    if {'measurement','independent'}<=requirements and 'official' not in requirements:
        return index
    return None


def distinct_query(first, candidate):
    first_sites=set(re.findall(r'\bsite:[a-z0-9.-]+',fold(first)))
    next_sites=set(re.findall(r'\bsite:[a-z0-9.-]+',fold(candidate)))
    if first_sites!=next_sites:
        return bool(re.findall(r'\w+',fold(candidate)))
    first_tokens=set(re.findall(r'\w+',fold(first)))
    next_tokens=set(re.findall(r'\w+',fold(candidate)))
    return bool(next_tokens) and (len(first_tokens&next_tokens)/len(first_tokens|next_tokens)<.8
                                  or len(next_tokens-first_tokens)>=3)


def _join_unique_terms(*parts):
    seen=set()
    words=[]
    for part in parts:
        for word in str(part or '').split():
            key=fold(word)
            if key and key not in seen:
                seen.add(key)
                words.append(word)
    return ' '.join(words)


def supplement_query(contract, coverage, first=''):
    if not coverage:
        coverage=[dict(status='missing') for _ in contract['criteria']]
    options = contract['options']
    targets = []
    for priority in PRIORITIES[:2]:
        for criterion, row in zip(contract['criteria'], coverage):
            if criterion['priority'] != priority or row['status'] == 'answered':
                continue
            requires = set(criterion['requires'])
            lane = ('official_options' if 'official' in requires else
                    'independent_options' if 'independent' in requires else 'options')
            missing = [i for i in range(len(options)) if i + 1 not in row.get(lane, ())]
            if not missing and 'official' in requires and 'independent' in requires:
                requires.remove('official')
                missing = [i for i in range(len(options)) if i + 1 not in row.get('independent_options', ())]
            if 'measurement' in requires or not missing:
                missing = list(range(len(options)))
            targets.append((criterion, requires, missing, row['status']))

    targets.sort(key=lambda target: (PRIORITIES.index(target[0]['priority']), target[3] != 'missing'))
    # A single search can still discover several uncovered dimensions. Use OR
    # lanes so a document does not need to discuss every term or every option.
    if len(targets) > 1 and all(c.get('terms') for c, _, _, _ in targets):
        lanes = []
        for criterion, requires, missing, _ in targets:
            lane = ''
            if 'official' in requires and not {'measurement', 'independent'} & requires:
                lane = _primary_query(contract, criterion, missing)
            if not lane:
                names = ' OR '.join(options[i] for i in missing)
                terms = criterion['terms']
                if 'measurement' in requires:
                    terms += ' (benchmark OR leaderboard)'
                elif 'independent' in requires and not _NON_OFFICIAL_TERMS.search(terms):
                    terms += ' (audit OR assessment)'
                lane = f'({names}) ({terms})'
            if len(' OR '.join(lanes + [f'({lane})'])) <= 300:
                lanes.append(f'({lane})')
                if len(lanes) == 2:
                    break
        combined = ' OR '.join(lanes)
        if len(lanes) > 1 and distinct_query(first, combined):
            return combined

    for criterion, requires, missing, _ in targets:
        query = ''
        if 'official' in requires and 'measurement' not in requires:
            query = _primary_query(contract, criterion, missing)
        if not query and criterion.get('terms'):
            kind = ('benchmark results same test setup methodology versions' if 'measurement' in requires else
                    'independent audit technical analysis' if 'independent' in requires else
                    'official documentation')
            query = _join_unique_terms(*(options[i] for i in missing), criterion['terms'], kind)
        for candidate in (query, criterion.get('supplement', '')):
            if 2 <= len(candidate) <= 300 and distinct_query(first, candidate):
                return candidate
    return ''


def option_supplement(contract, coverage, searched):
    """Prioritize a missing (option, criterion, evidence type) search lane."""
    options = contract['options']
    if not coverage:
        coverage = [{'status':'missing'} for _ in contract['criteria']]
    rows = zip(contract['criteria'], coverage)
    targets = []
    for index, (criterion, row) in enumerate(rows):
        if criterion['priority']=='additional' or row['status']=='answered':
            continue
        requires = criterion['requires']
        terms = criterion.get('terms') or criterion.get('supplement')
        if not terms:
            continue
        priority = PRIORITIES.index(criterion['priority'])
        if 'measurement' in requires:
            query = _join_unique_terms(*options,terms,'benchmark methodology same test')
            targets.append(((priority,False,index,0), query, dict(criterion=index+1, options=list(range(1,len(options)+1)),
                                                                  evidence='measurement')))
            continue
        for option, name in enumerate(options, 1):
            for lane, field, kind in (
                    ('official','official_options','dokümantasyon inceleme' if contract.get('language')=='tr' else 'documentation'),
                    ('independent','independent_options','inceleme karşılaştırma' if contract.get('language')=='tr' else 'independent review'),
                    ('document','options','rehber inceleme' if contract.get('language')=='tr' else 'documentation')):
                if (lane=='document' and {'official','independent'}.intersection(requires)
                        or lane!='document' and lane not in requires or option in row.get(field,())):
                    continue
                query = _join_unique_terms(name,terms,kind)
                if lane=='official':
                    site_query = _primary_query(contract,criterion,[option-1])
                    query = _join_unique_terms(name,site_query) if site_query else query
                weight=(priority,option in row.get('options',()),index,option)
                targets.append((weight,query,dict(criterion=index+1,options=[option],evidence=lane)))
    for _, query, target in sorted(targets,key=lambda entry:entry[0]):
        if len(query)<=300 and all(distinct_query(earlier,query) for earlier in searched):
            return query,target
    return '',{}


def reference_leads(plan, pages, limit=2):
    """Follow a small number of explicit measurement or audit citations."""
    contract = plan['comparison']
    requires = {kind for c in contract['criteria'] if c['priority'] != 'additional' for kind in c['requires']}
    if not requires & {'measurement', 'independent', 'current'}:
        return []
    known = {p['url'] for p in pages}
    ranked = {}
    for page in pages:
        for link in page.get('reference_links', ()):
            url = link['url']
            host = urlsplit(url).hostname or ''
            if url in known or is_pdf_url(url) or community_host(host):
                continue
            signal = fold(link['label'] + ' ' + url)
            if not _REFERENCE.search(signal) or disqualified_source(link, plan):
                continue
            if 'measurement' in requires:
                expected = re.search(r'bench|leaderboard|methodology|evaluation|results', signal)
            else:
                expected = re.search(r'audit|assessment|advisori|advisory|release.notes', signal)
            if not expected:
                continue
            context = fold(link.get('context', ''))
            score = (bool(re.search(r'original|official|conducted by|published by|results|report|leaderboard', signal)),
                     bool(_REFERENCE.search(context)),
                     host != (urlsplit(page['url']).hostname or ''))
            ranked[url] = max(score, ranked.get(url, score))
    return sorted(ranked,key=ranked.get,reverse=True)[:limit]


def documentation_leads(plan, pages, already_read, *, per_option=2):
    """Find missing documentation from links the project's site actually publishes."""
    contract = plan['comparison']
    sites = contract.get('official_sites', ())
    gaps = discovery_gaps(plan, pages)
    known = set(already_read) | {p['url'] for p in pages}
    chosen = []
    for index, site in enumerate(sites, 1):
        if not site:
            continue
        criteria = [criterion for criterion, gap in zip(contract['criteria'], gaps)
                    if criterion['priority'] != 'additional'
                    and index not in gap['official_options']
                    and not {'measurement', 'independent'} & set(criterion['requires'])]
        if not criteria:
            continue
        wanted = {word[:5] for c in criteria
                  for word in re.findall(r'[a-z]{4,}', fold(c.get('terms', '')))}
        ranked = {}
        for page in pages:
            if not _matches_official_site(urlsplit(page['url']).hostname or '', site):
                continue
            for link in page.get('reference_links', ()):
                url = link.get('url', '')
                p = urlsplit(url)
                if (url in known or p.scheme != 'https' or p.query or not _matches_official_site(p.hostname or '', site)
                        or p.path.lower().endswith(('.pdf', '.epub', '.zip', '.gz'))
                        or disqualified_source(link, plan)):
                    continue
                label = fold(link.get('label', '') + ' ' + re.sub(r'[/_-]', ' ', p.path))
                tokens = {word[:5] for word in re.findall(r'[a-z]{4,}', label)}
                score = len(wanted & tokens) * 2
                if re.search(r'\b(?:faq|manual|getting started|introduction)\b', label):
                    score += 1
                if score:
                    ranked[url] = max(ranked.get(url, 0), score * 4 + (2 if '/stable/' in p.path else 0))
        chosen.extend(sorted(ranked, key=ranked.get, reverse=True)[:per_option])
    return list(dict.fromkeys(chosen))


def discovery_gaps(plan, pages):
    """Find promising search lanes before drafting. These hints never verify claims."""
    contract = plan['comparison']
    sites = contract.get('official_sites', ())
    pages = [page for page in pages if not page.get('live_read_failed') and not disqualified_source(page, plan)]
    all_options = set(range(1, len(contract['options']) + 1))
    publishers = []
    for page in pages:
        host = urlsplit(page['url']).hostname or ''
        owners = {index for index, site in enumerate(sites, 1) if _matches_official_site(host, site)}
        mentioned = {index for index, option in enumerate(contract['options'], 1)
                     if re.search(r'(?<!\w)' + re.escape(fold(option)) + r'(?!\w)',
                                  fold(' '.join(str(page.get(key, '')) for key in ('title', 'text'))))}
        publishers.append((page, owners, owners or mentioned))

    rows = []
    for criterion in contract['criteria']:
        options, official, independent = set(), set(), set()
        measured_together = False
        requires = set(criterion['requires'])
        for page, owners, mentioned in publishers:
            if criterion.get('terms') and not relevance_score(criterion['terms'], page)[0]:
                continue
            if 'current' in requires and not page.get('published'):
                continue
            options.update(mentioned)
            official.update(owners)
            if not is_vendor_source(page['url'], page.get('text', ''), contract):
                independent.update(mentioned)
                if 'measurement' in requires and mentioned == all_options:
                    text = fold(page.get('title', '') + ' ' + page.get('text', ''))
                    measured_together |= bool(
                        _QUANT.search(text) and not _PROMO.search(text)
                        and (_FIRSTHAND.search(text) or (_RUN_DETAILS.search(text) and not _RETELLING.search(text)))
                    )
        needed = options
        if 'official' in requires and sites:
            needed = needed & official
        if 'independent' in requires:
            needed = needed & independent
        status = 'answered' if needed == all_options else 'partial' if needed else 'missing'
        if status == 'answered' and {'measurement', 'independent'} <= requires and not measured_together:
            status = 'partial'
        rows.append(dict(status=status, options=sorted(options), official_options=sorted(official),
                         independent_options=sorted(independent)))
    return rows


def discovery_score(plan, hit):
    """Use candidate and criterion terms for ordering, never as proof."""
    contract = plan['comparison']
    terms = [set(re.findall(r'\w+', fold(option))) for option in contract['options']]
    shared = set.intersection(*terms)
    options = sum(bool(relevance_score(' '.join(sorted(words - shared)), hit)[0]) for words in terms)
    dimensions = (plan.get('focus') or {}).get('dimensions', ())
    covered = sum(bool(relevance_score(dimension, hit)[0]) for dimension in dimensions)
    return options, covered


def discovery_key(plan, hit, query=''):
    """Candidate hints for ordering only. The independent verifier checks the page."""
    contract=plan['comparison']
    criteria=sorted(contract['criteria'],key=lambda c:PRIORITIES.index(c['priority']))
    primary=max(criteria,key=lambda c:relevance_score(c.get('terms',''),{'title':query})[0])
    requires=set(primary['requires'])
    parsed=urlsplit(hit['url'])
    host=(parsed.hostname or '').lower()
    is_pdf=is_pdf_url(hit['url'])
    is_community=community_host(host)
    sites=contract.get('official_sites',[])
    publishers=tuple(i for i,site in enumerate(sites) if _matches_official_site(host,site))
    text=fold(' '.join(str(hit.get(k,''))[:14000] for k in ('title','snippet','text')))
    match=_METHOD.search(text)
    promotion=bool(_PROMO.search(text))
    official='official' in requires and 'measurement' not in requires
    fit=discovery_score(plan,hit)
    if official:
        q_fold=fold(str(plan.get('user_query') or query or ''))
        wants_pre=bool(re.search(r'\b(?:beta|alpha|rc\d*|nightly|canary|dev|preview|on\s*surum)\b',q_fold))
        path_and_title=(parsed.path or '')+' '+str(hit.get('title') or '')
        is_pre=(not wants_pre) and bool(_PRERELEASE_DOC.search(path_and_title))
        is_stable=bool(_STABLE_DOC_PATH.search(parsed.path or ''))
        is_archived=bool(_ARCHIVED_DOC_PATH.search(parsed.path or ''))
        score=(bool(publishers),not is_community,not is_pdf,not is_pre,not is_archived,is_stable,bool(_DOC.search(text)),not promotion,*fit)
    else:
        is_vendor=bool(publishers) or ('independent' in requires and is_vendor_source(hit['url'],text,contract))
        has_quant=bool(_QUANT.search(text)) if 'measurement' in requires else True
        leaderboard=bool(_LEADERBOARD.search(text) and _RUN_DETAILS.search(text))
        firsthand=bool(_FIRSTHAND.search(text)) or (
            leaderboard and not _RETELLING.search(text) and not host.endswith(('.blogspot.com','.wordpress.com'))
            and not re.search(r'/blog[s]?/|/comparisons?/', parsed.path))
        retelling=(not firsthand) and bool(_RETELLING.search(text))
        original_measurement=('measurement' in requires and fit[0]>=2 and has_quant and firsthand)
        versions_in_method=original_measurement and bool(_VERSION_METHOD.search(text))
        freshness=(_freshness_tier(hit.get('published',''))
                   if ('current' in requires or plan.get('time')=='now' or plan.get('risk')=='models') else 0)
        score=(not promotion,not is_vendor,not is_community,not is_pdf,original_measurement,versions_in_method,
               not retelling,fit[0]>=2 and bool(match),freshness,bool(match),has_quant,fit[0],
               relevance_score(primary.get('terms',''),hit)[0],fit[1])
    return score,publishers


def disqualified_source(page, plan):
    """True only when hard policy rules deterministically bar a page from qualifying."""
    contract = (plan or {}).get('comparison')
    if not contract or not isinstance(page, dict):
        return False
    url = str(page.get('url') or '')
    host = (urlsplit(url).hostname or '').lower()
    if community_host(host):
        return True
    required = [c for c in contract['criteria'] if c['priority'] != 'additional']
    if required and all('independent' in c['requires'] and 'official' not in c['requires'] for c in required):
        text = ' '.join(str(page.get(k, ''))[:8000] for k in ('title', 'snippet', 'text'))
        if is_vendor_source(url, text, contract):
            return True
    return False


def review_guidance():
    return (
        'Karşılaştırma sözleşmesinde her coverage satırına evidence dizisi ekle. Her kayıt '
        '{"claim":"C1","source":"S1","kind":"benchmark|study|audit|review|official|project|community|sponsored|marketing|unknown",'
        '"options":[1,2],"independent":true,"comparable":true,"current":true} biçiminde. '
        'options plan sırasına göre 1 tabanlıdır; yalnız bu kaynağın bu iddia için doğrudan kapsadığı seçenekleri yaz. '
        'İddianın dayandığı gerçek alıntıya ait kaynak kimliğini kullan. Kanıt yoksa evidence boş. '
        'Her kaynak türünü yazar/yayıncı, ürüne ya da sponsora ilişkisi, yöntemi, doğrudan test verisi ve tarihle değerlendir. '
        'Kendisini bağımsız diye tanıtması veya alan adı yetmez. Üretici testi, sponsorlu sonuç, yönlendirme komisyonlu tanıtım, '
        'forum yorumu ve başkasının testini özetleyen yazı kendi bağımsız ölçümü değildir. Emin değilsen independent false. '
        'comparable true: aynı yazarın aynı test düzeneğinde (ör. yeni/varsayılan profil, aynı sekme/iş yükü ve aynı metrik/birim) '
        'seçenekleri doğrudan ölçmesi yeterlidir; tek tek donanım modeli yazılmaması comparable false nedeni değildir. '
        'Farklı araç, ayar, birim veya iş yükü kullanılmışsa comparable false. '
        'Model sürümü, onu çalıştıran ajan/harness, test seti ve test tarihi ayrı olgulardır. Farklı düzeneklerden alınan sonuçlar yalnız kendi koşullarında bağlam olabilir. '
        'current true yalnız ilgili sürüm veya dönem kanıtlanıyorsa; erişim/tarama tarihi ölçüm tarihi değildir. '
        'official veya project kullanırken metni gerçekten seçenek sahibinin kendi belgesi olarak doğrula. '
        'Bir üreticinin rakibi hakkında yazması rakibin kendi resmî belgesi değildir. '
        'Farklı ürün neslinde, birim veya test ortamında çıkan sayıları üstünlük diye kabul etme. '
        'Öncelikli ölçütler karşılanınca seçenekler ve koşullar için kanıta dayanan sonuç ver. '
        'Açık aday listesiyle tüm piyasayı kapsadığını ileri sürme. '
    )


def _proof_rows(rows, sources_by_claim, option_count):
    if not isinstance(rows, list):
        return []
    result = []
    for proof in rows:
        if not isinstance(proof, dict):
            continue
        claim, source, kind = (proof.get(key) for key in ('claim', 'source', 'kind'))
        options = proof.get('options')
        if (not isinstance(claim, str) or not isinstance(source, str) or kind not in PROOF_TYPES
                or source not in sources_by_claim.get(claim, ()) or not isinstance(options, list)
                or not options or any(type(i) is not int or not 1 <= i <= option_count for i in options)):
            continue
        result.append(dict(claim=claim, source=source, kind=kind, options=set(options),
                           independent=proof.get('independent') is True and kind in INDEPENDENT_TYPES,
                           comparable=proof.get('comparable') is True, current=proof.get('current') is True))
    return result


_REFERENCE_WIKI_HOSTS = {
    'en.wikipedia.org', 'tr.wikipedia.org',
    'wiki.archlinux.org', 'wiki.debian.org', 'wiki.gentoo.org',
    'docs.kernel.org', 'developer.mozilla.org',
}


def _is_open_reference_host(url):
    host = (urlsplit(str(url or '')).hostname or '').lower().removeprefix('www.')
    return host in _REFERENCE_WIKI_HOSTS


def evaluate_dimension(row, criterion, claims, option_count, *, official_sites=(), source_urls=None, language='auto'):
    """An exact cited source must cover each applicable evidence requirement."""
    sources_by_claim = {c['id']: {s['source'] for s in c['support']} for c in claims}
    proofs = _proof_rows(row.get('evidence'), sources_by_claim, option_count)
    requires = set(criterion['requires'])
    context = row.get('basis') == 'context' and 'measurement' in requires
    measurement = 'measurement' in requires
    document_only = not ({'official', 'independent', 'measurement'} & requires)
    # Live official/project documentation is frequently undated (evergreen docs).
    # Do not drop official documentation claims on non-measurement criteria solely because 'current' was requested.
    # For document-only architectural criteria, also accept recognized open technical references even if review marks kind='unknown'.
    valid = [
        p for p in proofs
        if (context or 'current' not in requires or p['current']
            or (not measurement and p['kind'] in ('official', 'project')))
        and (
            p['kind'] not in ('sponsored', 'marketing', 'unknown', 'community')
            or (
                document_only
                and p['kind'] == 'unknown'
                and source_urls
                and _is_open_reference_host(source_urls.get(p['source'], ''))
            )
        )
    ]
    if source_urls:
        valid=[p for p in valid if not community_host(urlsplit(source_urls.get(p['source'],'')).hostname or '')]
    source_options = {}
    if measurement and not context:
        comparable_indep = [p for p in valid if p['comparable'] and p['independent']]
        for p in comparable_indep:
            source_options.setdefault(p['source'], set()).update(p['options'])
        valid = [p for p in comparable_indep if len(source_options.get(p['source'], ())) >= 2]

    # An unsupported citation may not be attached to a qualifying claim.
    verified_citations = {(p['claim'], p['source']) for p in valid}
    ids = {cid for cid, sources in sources_by_claim.items()
           if sources and all((cid, source) in verified_citations for source in sources)}
    valid = [p for p in valid if p['claim'] in ids]
    covered = set().union(*(p['options'] for p in valid))
    if context:
        return ids, False, dict(options=[],official_options=[],independent_options=[],
                                context_options=sorted(covered),types=sorted({p['kind'] for p in valid}))
    official=set()
    for proof in valid:
        if proof['kind'] not in ('official','project'):
            continue
        host=(urlsplit((source_urls or {}).get(proof['source'],'')).hostname or '').lower()
        owners={i+1 for i,site in enumerate(official_sites) if _matches_official_site(host,site)}
        if official_sites and source_urls:
            # Host matching never grants official status. It only limits the
            # ownership of proof already classified as official by review.
            undeclared={i+1 for i,site in enumerate(official_sites) if not site}
            official.update(proof['options'] & (owners or undeclared))
        else:
            official.update(proof['options'])
    independent = set().union(*(p['options'] for p in valid if p['independent'] and not any(
        _matches_official_site(urlsplit((source_urls or {}).get(p['source'], '')).hostname or '', site)
        for site in official_sites if site
    )))
    tr_non_tr_official = (
        language == 'tr'
        and 'official' in requires
        and bool(official_sites)
        and not any(site.endswith('.tr') for site in official_sites if site)
    )
    official_met = ('official' not in requires or len(official) == option_count
                    or (tr_non_tr_official and len(covered) == option_count and bool(independent)))
    completed = (len(covered) == option_count
                 and official_met
                 and ('independent' not in requires or len(independent) == option_count)
                 and (not measurement or any(len(source_options.get(p['source'], p['options'])) == option_count for p in valid)))
    diagnostics = dict(options=sorted(covered), official_options=sorted(official),
                       independent_options=sorted(independent), types=sorted({p['kind'] for p in proofs}))
    return ids, completed, diagnostics


_BENCHMARK_COND_RE = re.compile(
    r'\b(1080p|1440p|2160p|4k|ultra|high|medium|low|ray\s*tracing|fsr(?:\s*\d(?:\.\d)?)?|dlss(?:\s*\d(?:\.\d)?)?|xess|native|'
    r'vulkan|dx12|opengl|rocm|opencl|linux|windows\s*11|windows\s*10|mesa(?:\s*\d+\.\d+)?|radv|wayland|x11|steam\s*play|proton|'
    r'radeon|geforce|ryzen|core\s*i\d|core\s*ultra)\b',
    re.I,
)
_GPU_MODEL_RE = re.compile(
    r'\b((?:AMD\s+)?Radeon\s+RX\s+\d{3,4}(?:\s*(?:XT|XTX|GRE))?(?:\s+\d+GB)?|'
    r'(?:NVIDIA\s+)?GeForce\s+RTX\s+\d{3,4}(?:\s*(?:Ti|SUPER))?(?:\s+\d+GB)?|'
    r'Intel\s+Arc\s+[AB]\d{3}(?:\s+\d+GB)?)\b',
    re.I,
)
_CPU_MODEL_RE = re.compile(
    r'\b((?:AMD\s+)?Ryzen\s+[3579]\s+\d{4}[A-Z0-9]*|'
    r'(?:Intel\s+)?Core\s+(?:i[3579]|Ultra\s+[579])\s*-?\s*\d{3,5}[A-Z0-9]*)\b',
    re.I,
)
_DRIVER_RE = re.compile(
    r'\b(Mesa\s+\d+\.\d+(?:\.\d+)?|ROCm\s+\d+\.\d+(?:\.\d+)?|Linux\s+\d+\.\d+(?:\.\d+)?|'
    r'RADV|AMDGPU|NVIDIA\s+\d{3}\.\d+)\b',
    re.I,
)
_FPS_METRIC_RE = re.compile(
    r'(?i)(?:\b\d+(?:[.,]\d+)?\s*(?:avg\s*)?fps\b|'
    r'\b1%\s*low\s*[:=]?\s*\d+(?:[.,]\d+)?\s*fps?\b|'
    r'\b\d+(?:[.,]\d+)?x\s+(?:the\s+)?performance\b|'
    r'\b\d+(?:[.,]\d+)?%\s*(?:faster|slower|higher|lower|better|of\s+the\s+performance)\b|'
    r'\b(?:around|about)?\s*\d+(?:[.,]\d+)?%\s+the\s+performance\b)'
)
_POWER_W_RE = re.compile(
    r'(?i)\b(?:average|peak|avg|max|consuming(?:\s+around)?|draw\w*|tdp|tbp)?\s*(\d{2,4}(?:\.\d+)?)\s*(?:watts?|W)\b'
)
_GAME_WORKLOAD_RE = re.compile(
    r'\b(Counter-Strike\s*2|CS2|Cyberpunk\s*2077|Grand\s*Theft\s*Auto\s*5|GTA\s*V|Shadow\s*of\s*the\s*Tomb\s*Raider|'
    r'Hitman\s*3|F1\s*202\d|Dirt\s*Rally\s*2\.0|Blender|Geekbench|3DMark|FurMark|Unigine|GravityMark|'
    r'Vulkan\s*Compute|ROCm|Llama\.cpp|OpenCL|Kdenlive|Shotcut|DaVinci\s*Resolve)\b',
    re.I,
)


def extract_benchmark_record(page, *, contract=None):
    """Extract structured benchmark conditions, hardware, drivers, FPS/relative performance, and power."""
    url = str(page.get('url') or '').strip()
    title = str(page.get('title') or '').strip()
    text = str(page.get('text') or '')
    published = str(page.get('published') or '').strip()
    blob = title + '\n' + text
    host = (urlsplit(url).hostname or '').lower().removeprefix('www.')
    official_sites = (contract or {}).get('official_sites') or ()
    is_off = any(_matches_official_site(host, s) for s in official_sites if s)
    is_vendor = is_off or (bool(contract) and is_vendor_source(url, text, contract))

    quants = list(dict.fromkeys(m.group(0).strip() for m in _QUANT.finditer(text)))[:12]
    fps_metrics = list(dict.fromkeys(' '.join(m.group(0).split()) for m in _FPS_METRIC_RE.finditer(text)))[:10]
    power_watts = list(dict.fromkeys(' '.join(m.group(0).split()) for m in _POWER_W_RE.finditer(text)))[:6]
    gpus = list(dict.fromkeys(' '.join(m.group(1).split()) for m in _GPU_MODEL_RE.finditer(blob)))[:8]
    cpus = list(dict.fromkeys(' '.join(m.group(1).split()) for m in _CPU_MODEL_RE.finditer(blob)))[:6]
    drivers = list(dict.fromkeys(' '.join(m.group(1).split()) for m in _DRIVER_RE.finditer(blob)))[:8]
    workloads = list(dict.fromkeys(' '.join(m.group(1).split()) for m in _GAME_WORKLOAD_RE.finditer(blob)))[:10]
    conds = sorted({m.group(1).lower() for m in _BENCHMARK_COND_RE.finditer(blob)})

    resolutions = sorted({c for c in conds if c in ('1080p', '1440p', '2160p', '4k')})
    os_list = sorted({'windows' if c.startswith('windows') else c for c in conds if c in ('linux', 'windows 11', 'windows 10')})
    settings = sorted({c for c in conds if c in ('ultra', 'high', 'medium', 'low')})
    upscaling = sorted({c for c in conds if c.startswith(('fsr', 'dlss', 'xess')) or c == 'native'})
    has_rt = any(c.replace(' ', '') == 'raytracing' for c in conds)

    return {
        'url': url,
        'title': title[:140],
        'published': published,
        'provenance': 'official' if is_off else ('vendor' if is_vendor else 'independent'),
        'has_methodology': bool(_METHOD.search(fold(text))),
        'gpu_models': gpus,
        'cpu_models': cpus,
        'os': os_list,
        'drivers': drivers,
        'workloads': workloads,
        'resolutions': resolutions,
        'settings': settings,
        'ray_tracing_mentioned': has_rt,
        'upscaling': upscaling,
        'fps_or_perf_metrics': fps_metrics,
        'power_metrics': power_watts,
        'measurements': quants,
        'conditions': conds,
    }


_RETAIL_AND_NOISE_BENCH_HOSTS = frozenset({
    'hepsiburada.com', 'trendyol.com', 'incehesap.com', 'itopya.com', 'n11.com',
    'vatanbilgisayar.com', 'sinerji.gen.tr', 'akakce.com', 'epey.com', 'cimri.com',
    'amazon.com', 'amazon.com.tr', 'ebay.com', 'newegg.com', 'bestbuy.com',
    'youtube.com', 'youtu.be', 'tiktok.com', 'instagram.com', 'facebook.com',
    'x.com', 'twitter.com', 'reddit.com', 'pinterest.com',
    'pc-builds.com', 'fpshq.com', 'technical.city', 'versus.com', 'userbenchmark.com',
})

_CREDIBLE_BENCHMARK_HOSTS = (
    'phoronix.com',
    'techspot.com',
    'tomshardware.com',
    'notebookcheck.net',
    'techpowerup.com',
    'guru3d.com',
    'kitguru.net',
    'igorslab.de',
    'eurogamer.net',
    'digitalfoundry.net',
    'anandtech.com',
    'arstechnica.com',
    'lwn.net',
    'amd.com',
    'nvidia.com',
    'intel.com',
)


def _bench_host_score(url: str) -> int:
    host = (urlsplit(str(url or '')).hostname or '').lower().removeprefix('www.')
    if not host:
        return -10
    if any(host == bad or host.endswith('.' + bad) for bad in _RETAIL_AND_NOISE_BENCH_HOSTS):
        return -10
    if community_host(host) or '/sosyal/' in str(url or '').lower() or '/forum' in str(url or '').lower():
        return -5
    for idx, good in enumerate(_CREDIBLE_BENCHMARK_HOSTS):
        if host == good or host.endswith('.' + good):
            return 20 - min(idx, 12)
    return 1


def fetch_hardware_benchmark_pages(
    model_name,
    *,
    reader=None,
    max_pages=4,
    exclude_urls=(),
    include_windows_sources=False,
    search_broker=None,
    endpoint='',
):
    """Discover and read free, robots-compliant public hardware benchmark reviews (0 paid search APIs).

    Combines Phoronix Linux reviews with bounded alternative credible independent reviews
    (e.g. TechSpot, Tom's Hardware, Notebookcheck, TechPowerUp where access policies permit,
    discovered dynamically via English SearXNG when available) while rejecting retail/spam sites.
    """
    from urllib.parse import quote_plus
    from .web import read_page
    reader = reader or (lambda u: read_page(u, structured_tables=True))
    cleaned = re.sub(r'\b(?:amd|nvidia|intel)\s+', '', str(model_name or '').strip(), flags=re.I)
    cleaned = re.sub(r'\s*\([^)]*\)\s*', ' ', cleaned)
    cleaned = ' '.join(cleaned.split())
    if len(cleaned) < 3:
        return []
    tokens = [t.casefold() for t in re.findall(r'[a-z0-9]{2,}', cleaned)]
    seen = set(exclude_urls or ())
    collected = []

    # 1. Phoronix Linux review discovery (free, robots-compliant)
    search_url = f'https://www.phoronix.com/search/{quote_plus(cleaned)}'
    review_candidates = []
    try:
        search_page = reader(search_url)
        for link in (search_page.get('reference_links') or ()):
            u = str(link.get('url') or '').strip()
            lbl = str(link.get('label') or '').casefold()
            if not u or u in seen or '/review/' not in u:
                continue
            hay = (lbl + ' ' + u.casefold())
            hits = sum(1 for t in tokens if t in hay)
            if hits >= max(2, len(tokens) - 1):
                is_gaming_or_perf = ('compute' not in lbl and 'rocm' not in lbl)
                review_candidates.append((is_gaming_or_perf, hits, u))
        review_candidates.sort(key=lambda x: (x[0], x[1]), reverse=True)
    except Exception:
        review_candidates = []

    phoronix_budget = max(1, max_pages - 2) if include_windows_sources else max_pages
    if review_candidates:
        top_url = review_candidates[0][2]
        try:
            p1 = reader(top_url)
            collected.append(p1)
            seen.add(top_url)
            sub_urls = sorted(
                {
                    str(l.get('url') or '')
                    for l in (p1.get('reference_links') or ())
                    if str(l.get('url') or '').startswith(top_url.rstrip('/') + '/')
                    and str(l.get('url') or '').rsplit('/', 1)[-1].isdigit()
                },
                key=lambda u: int(u.rsplit('/', 1)[-1]),
            )
            follow_targets = []
            if sub_urls:
                follow_targets.append(sub_urls[0])
                if len(sub_urls) >= 2 and sub_urls[-1] != sub_urls[0]:
                    follow_targets.append(sub_urls[-1])
            if len(review_candidates) > 1 and len(collected) + len(follow_targets) < phoronix_budget:
                follow_targets.append(review_candidates[1][2])
            for u in follow_targets:
                if len(collected) >= phoronix_budget or u in seen:
                    break
                try:
                    pg = reader(u)
                    collected.append(pg)
                    seen.add(u)
                except Exception:
                    continue
        except Exception:
            pass

    # 2. Bounded alternative independent cross-OS / Windows benchmark discovery via English SearXNG
    if include_windows_sources and len(collected) < max_pages and search_broker is not None and endpoint:
        alt_queries = [
            f'{model_name} review 1080p 1440p gaming benchmark FPS',
            f'{model_name} Linux vs Windows gaming performance benchmark',
        ]
        alt_candidates = []
        for aq in alt_queries:
            try:
                res = search_broker.search(
                    aq, 'web', False, 'searxng', endpoint, False, False, language='en', planned=True
                )
            except Exception:
                continue
            for hit in (res.get('hits') or ()):
                u = str(hit.get('url') or '').strip()
                title = str(hit.get('title') or '').casefold()
                if not u or u in seen:
                    continue
                bscore = _bench_host_score(u)
                if bscore < 0:
                    continue
                hay = title + ' ' + u.casefold()
                tok_hits = sum(1 for t in tokens if t in hay)
                if tok_hits < max(2, len(tokens) - 1):
                    continue
                is_win_or_review = int(any(w in hay for w in ('review', 'benchmark', 'windows', '1080p', '1440p', 'gaming', 'fps')))
                alt_candidates.append((bscore, is_win_or_review, tok_hits, u))
            if len(alt_candidates) >= 4:
                break
        alt_candidates.sort(key=lambda x: (x[0], x[1], x[2]), reverse=True)
        tried_hosts = {(urlsplit(p.get('url', '')).hostname or '').lower().removeprefix('www.') for p in collected}
        # Prefer distinct credible publications first
        ordered_urls = []
        for _, _, _, u in alt_candidates:
            h = (urlsplit(u).hostname or '').lower().removeprefix('www.')
            if u not in seen and h not in tried_hosts and u not in ordered_urls:
                ordered_urls.append(u)
        for _, _, _, u in alt_candidates:
            if u not in seen and u not in ordered_urls:
                ordered_urls.append(u)
        for u in ordered_urls[:5]:
            if len(collected) >= max_pages:
                break
            try:
                pg = reader(u)
                if isinstance(pg, dict) and len(str(pg.get('text') or '')) >= 240:
                    collected.append(pg)
                    seen.add(u)
            except Exception:
                continue

    return collected


def normalize_hardware_model(raw: str) -> str:
    """Normalize verbose lspci/CPU inventory strings into a clean benchmarkable model name.

    Example:
      'Advanced Micro Devices, Inc. [AMD/ATI] Navi 44 [Radeon RX 9050 / 9060 XT] (rev c0)'
      -> 'AMD Radeon RX 9060 XT'
    """
    text = str(raw or '').strip()
    if not text:
        return ''
    low = text.casefold()
    vendor = ''
    if 'amd' in low or 'radeon' in low or 'ryzen' in low:
        vendor = 'AMD'
    elif 'nvidia' in low or 'geforce' in low or 'rtx' in low or 'gtx' in low:
        vendor = 'NVIDIA'
    elif 'intel' in low or 'core(' in low or 'arc ' in low:
        vendor = 'Intel'

    # Prefer bracketed GPU/product marketing string like '[Radeon RX 9050 / 9060 XT]' or '[GeForce RTX 4070]'
    brackets = re.findall(r'\[([^\]]+)\]', text)
    picked = ''
    for b in reversed(brackets):
        bl = b.casefold()
        if any(k in bl for k in ('radeon', 'geforce', 'rtx', 'gtx', 'arc', 'rx ', 'rx', 'vega', 'quadro', 'ryzen', 'core')):
            picked = b.strip()
            break
    if not picked:
        picked = re.sub(r'\s*\([^)]*\)\s*', ' ', text)
        picked = re.sub(r'\b\d+-Core\s+Processor\b', '', picked, flags=re.I)
        picked = re.sub(r'\bwith\s+Radeon\s+Graphics\b', '', picked, flags=re.I)
        picked = ' '.join(picked.split())
    else:
        # Handle PCI ID slash aliases like 'Radeon RX 9050 / 9060 XT' -> 'Radeon RX 9060 XT'
        if '/' in picked:
            parts = [p.strip() for p in picked.split('/') if p.strip()]
            if len(parts) >= 2:
                first_prefix = re.sub(r'\b\d{3,5}\s*(?:xt|xtx|ti|super|gre|pro)?\b.*$', '', parts[0], flags=re.I).strip()
                last_part = parts[-1]
                if first_prefix and not last_part.casefold().startswith(first_prefix.casefold()):
                    picked = f"{first_prefix} {last_part}".strip()
                else:
                    picked = last_part
    picked = ' '.join(picked.split())
    if vendor and not picked.casefold().startswith(vendor.casefold()):
        picked = f"{vendor} {picked}"
    return picked


def classify_hardware_benchmark_query(query: str, *, hardware_context=None, prior_ctx=None) -> dict | None:
    """Classify local-hardware benchmark queries and contextual OS/more-sources follow-ups."""
    raw = str(query or '').strip()
    if not raw or len(raw) > 220:
        return None
    folded = fold(raw).replace("'", '').replace('’', '').strip(' ?!.')
    hw = hardware_context if isinstance(hardware_context, dict) else {}
    gpu_model = normalize_hardware_model(hw.get('gpu') or hw.get('gpu_model') or '')
    cpu_model = normalize_hardware_model(hw.get('cpu') or hw.get('cpu_model') or '')

    # 1. Initial local GPU/CPU benchmark query
    asks_bench = bool(re.search(
        r'\b(?:oyun\s+test\w*|benchmark\w*|testlerin\w*|fps\s+test\w*|performans\w*|inceleme\w*|'
        r'windows\w*\s+gore|linux\w*\s+gore|linux\w*\s+windows\w*)\b',
        folded,
    ))
    asks_my_gpu = bool(re.search(r'\b(?:(?:benim|sistemimdeki|bilgisayarimdaki)\s+(?:ekran\s+kart\w*|gpu)|ekran\s+kartim\w*|gpum)\b', folded))
    asks_my_cpu = bool(re.search(r'\b(?:(?:benim|sistemimdeki|bilgisayarimdaki)\s+(?:islemci\w*|cpu)|islemcim\w*|cpum)\b', folded))
    if asks_bench and asks_my_gpu and gpu_model:
        os_cmp = bool(re.search(r'\b(?:windows\w*|linux\w*\s+windows\w*|windows\w*\s+gore)\b', folded))
        return {
            'mode': 'os_compare' if os_cmp else 'initial',
            'hardware_kind': 'gpu',
            'model': gpu_model,
            'query': f'{gpu_model} Linux vs Windows gaming performance benchmark' if os_cmp else f'{gpu_model} Linux gaming performance review benchmark',
            'exclude_urls': [],
        }
    if asks_bench and asks_my_cpu and cpu_model:
        os_cmp = bool(re.search(r'\b(?:windows\w*|linux\w*\s+windows\w*|windows\w*\s+gore)\b', folded))
        return {
            'mode': 'os_compare' if os_cmp else 'initial',
            'hardware_kind': 'cpu',
            'model': cpu_model,
            'query': f'{cpu_model} Linux vs Windows performance benchmark' if os_cmp else f'{cpu_model} Linux performance review benchmark',
            'exclude_urls': [],
        }

    # 2. Contextual follow-up when a hardware benchmark subject is active in this conversation
    if isinstance(prior_ctx, dict) and prior_ctx.get('model'):
        model = str(prior_ctx['model']).strip()
        kind = str(prior_ctx.get('hardware_kind') or 'gpu')
        seen_urls = [str(u) for u in (prior_ctx.get('seen_urls') or ()) if u]
        if re.search(r'\b(?:windows\w*\s+gore|linux\w*\s+windows\w*|windows\s+karsilastir\w*|windows\s+fark\w*)\b', folded):
            return {
                'mode': 'os_compare',
                'hardware_kind': kind,
                'model': model,
                'query': f'{model} Linux vs Windows gaming performance benchmark comparison',
                'exclude_urls': [],
            }
        if re.search(
            r'\b(?:baska\s+(?:kaynak\w*|yer\w*|site\w*|test\w*)|farkli\s+(?:kaynak\w*|yer\w*|site\w*)|'
            r'diger\s+(?:kaynak\w*|test\w*)|daha\s+fazla\s+kaynak)\b',
            folded,
        ):
            return {
                'mode': 'more_sources',
                'hardware_kind': kind,
                'model': model,
                'query': f'{model} gaming benchmark review TechSpot Tom\'s Hardware Notebookcheck Linux Windows',
                'exclude_urls': seen_urls,
            }
    return None


def resolve_comparative_subject(query, *, hardware_context=None, prior_options=()):
    """Deterministically resolve comparative/benchmark subject(s) and relevant search queries without live LLM calls."""
    raw = str(query or '').strip()
    folded = fold(raw)
    hw = hardware_context if isinstance(hardware_context, dict) else {}
    gpu_model = str(hw.get('gpu') or hw.get('gpu_model') or '').strip()
    cpu_model = str(hw.get('cpu') or hw.get('cpu_model') or '').strip()

    # 1. Local hardware benchmark/spec resolution ("benim ekran kartının benchmark sonuçlarına bi bak")
    if re.search(r'\b(?:benim|sistemimdeki|bilgisayarimdaki)\s+(?:ekran\s+kart\w*|gpu)\b', folded):
        subject = gpu_model or 'kullanıcı ekran kartı (donanım envanteri eksik)'
        return {
            'kind': 'hardware_benchmark',
            'options': [subject],
            'resolved_from_local_hardware': bool(gpu_model),
            'open_set': False,
            'queries': (
                [f'{gpu_model} Linux benchmark performance review', f'{gpu_model} specifications TechPowerUp Phoronix']
                if gpu_model else []
            ),
            'missing_context': '' if gpu_model else 'Yerel GPU modeli donanım envanterinden alınamadı.',
        }
    if re.search(r'\b(?:benim|sistemimdeki|bilgisayarimdaki)\s+(?:islemci\w*|cpu)\b', folded):
        subject = cpu_model or 'kullanıcı işlemcisi (donanım envanteri eksik)'
        return {
            'kind': 'hardware_benchmark',
            'options': [subject],
            'resolved_from_local_hardware': bool(cpu_model),
            'open_set': False,
            'queries': [f'{cpu_model} Linux benchmark review'] if cpu_model else [],
            'missing_context': '' if cpu_model else 'Yerel CPU modeli donanım envanterinden alınamadı.',
        }

    # 2. Explicit binary comparison ("gemini mi claude mu daha iyi kod yazıyor", "X vs Y", "kdenlive ile shotcut arasında")
    m_pair = re.search(
        r'\b([A-Za-z0-9ÇĞİÖŞÜçğıöşü.+-]{2,30})\s+(?:vs\.?|versus|mi|mı|mu|mü|ile)\s+([A-Za-z0-9ÇĞİÖŞÜçğıöşü.+-]{2,30})\b',
        raw,
        re.I,
    )
    if m_pair and fold(m_pair.group(1)) != fold(m_pair.group(2)):
        opt_a, opt_b = m_pair.group(1).strip(), m_pair.group(2).strip()
        if fold(opt_a) not in ('benim', 'linux', 'icin', 'en', 'daha', 'bu', 'su') and fold(opt_b) not in ('arasinda', 'icin', 'daha', 'en'):
            return {
                'kind': 'binary_comparison',
                'options': [opt_a, opt_b],
                'resolved_from_local_hardware': False,
                'open_set': False,
                'queries': [f'{opt_a} vs {opt_b} independent benchmark comparison', f'{opt_a} {opt_b} coding benchmark methodology'],
                'missing_context': '',
            }

    # 3. Deictic follow-up referencing prior options ("bu iki program arasında ne fark var", "hangisi daha az ram yiyor")
    if re.search(r'\b(?:bu\s+iki|ikisi|hangisi\s+daha)\b', folded):
        opts = [str(o).strip() for o in (prior_options or ()) if str(o).strip()][:4]
        return {
            'kind': 'contextual_comparison',
            'options': opts,
            'resolved_from_local_hardware': False,
            'open_set': len(opts) < 2,
            'queries': (
                [f'{" vs ".join(opts[:2])} comparison memory usage benchmark']
                if len(opts) >= 2 else []
            ),
            'missing_context': '' if len(opts) >= 2 else 'Önceki sohbette karşılaştırılacak iki seçenek belirtilmemiş.',
        }

    # 4. Open-set recommendation ("linux için en iyi ücretsiz video düzenleme programı hangisi")
    return {
        'kind': 'open_recommendation',
        'options': [],
        'resolved_from_local_hardware': False,
        'open_set': True,
        'queries': [f'{raw} comparison benchmark official documentation'],
        'missing_context': '',
    }


def build_comparative_evidence_brief(query, pages, *, hardware_context=None, prior_options=()):
    """Structured evidence extractor strictly separating retrieved evidence from live model synthesis.

    Preserves GPU/CPU/OS/driver/workload/resolution/settings/FPS/power/ray-tracing/upscaling
    measurements, publication dates, official vs independent provenance, source URLs, and
    detects incompatible benchmark conditions so incompatible numbers are never averaged.
    """
    subject = resolve_comparative_subject(query, hardware_context=hardware_context, prior_options=prior_options)
    contract = {
        'options': subject['options'],
        'official_sites': resolve_official_sites({'options': subject['options']}),
    }
    records = []
    all_conditions = set()
    resolutions_seen = set()
    os_seen = set()
    rt_states = set()
    upscaling_seen = set()
    for page in (pages or ()):
        if not isinstance(page, dict) or page.get('live_read_failed') or page.get('read_error'):
            continue
        rec = extract_benchmark_record(page, contract=contract)
        all_conditions.update(rec['conditions'])
        resolutions_seen.update(rec['resolutions'])
        os_seen.update(rec['os'])
        rt_states.add(bool(rec['ray_tracing_mentioned']))
        upscaling_seen.update(rec['upscaling'])
        records.append(rec)

    incomparable_warnings = []
    if len(resolutions_seen) > 1:
        incomparable_warnings.append(
            f"Farklı çözünürlük koşulları tespit edildi ({', '.join(sorted(resolutions_seen))}); doğrudan sayısal karşılaştırma yapılmadan koşullar ayrıştırılmalıdır."
        )
    if len(os_seen) > 1:
        incomparable_warnings.append(
            f"Farklı işletim sistemi koşulları tespit edildi ({', '.join(sorted(os_seen))}); sürücü/OS farkı nedeniyle ölçüm koşulları ayrı belirtilmelidir."
        )
    if len(rt_states) > 1:
        incomparable_warnings.append(
            "Ray Tracing açık ve kapalı/belirtilmemiş koşullar birlikte görüldü; RT sonuçları ayrı raporlanmalıdır."
        )
    if 'native' in upscaling_seen and any(u != 'native' for u in upscaling_seen):
        incomparable_warnings.append(
            f"Doğal çözünürlük ile ölçekleme ({', '.join(sorted(u for u in upscaling_seen if u != 'native'))}) sonuçları karışık; tek ortalama alınmamalıdır."
        )
    return {
        'subject': subject,
        'evidence_count': len(records),
        'official_count': sum(1 for r in records if r['provenance'] == 'official'),
        'independent_count': sum(1 for r in records if r['provenance'] == 'independent'),
        'dated_count': sum(1 for r in records if r['published']),
        'records': records,
        'conditions_observed': sorted(all_conditions),
        'incomparable_warnings': incomparable_warnings,
        'synthesis_executed': False,
        'synthesis_note_tr': 'Yalnızca yapısal kanıt çıkarımı yapıldı; canlı AI model sentezi bu aşamada çalıştırılmadı.',
    }
