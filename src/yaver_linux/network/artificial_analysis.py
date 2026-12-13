"""Modular Artificial Analysis adapter (one independent benchmark provider among many).

Supports two strictly bounded, policy-compliant paths:
1. Public web leaderboard (https://artificialanalysis.ai/leaderboards/models,
   robots.txt Allow: /), parsing structured model metrics while keeping model
   benchmarks strictly separate from agentic evaluations.
2. Optional official Free Data API (/api/v2/language/models/free) when a user
   has explicitly stored an 'artificial-analysis' API key in OS Secret Service.
   Paid Pro endpoints are never enabled automatically.
"""
from datetime import datetime, timezone
from html.parser import HTMLParser
from http.client import HTTPException
import json
import re
import ssl
import time

from .relevance import fold
from .research_cache import AI_MODELS_MAX_AGE, SCHEMA_VERSIONS
from .services import PinnedHTTPS
from .source_catalog import SHARED_CACHE
from .web import read_document, request
from ..time_format import TURKEY_TZ

AI_MODELS_SCHEMA_VERSION = SCHEMA_VERSIONS['ai_models']

LEADERBOARD_URL = 'https://artificialanalysis.ai/leaderboards/models'
EVALUATIONS_URL = 'https://artificialanalysis.ai/evaluations'
FREE_API_URL = 'https://artificialanalysis.ai/api/v2/language/models/free'
TBENCH_URL = 'https://www.tbench.ai/leaderboard/terminal-bench/2.0'
ATTRIBUTION = 'Artificial Analysis (https://artificialanalysis.ai/)'
TBENCH_ATTRIBUTION = 'Terminal-Bench 2.0 (https://www.tbench.ai/leaderboard/terminal-bench/2.0)'

_API_RETRY_AFTER = 0.0
_LOCAL_FREE_API_CALLS = 0
_LAST_SERVER_QUOTA = {}
_REQUIRED_COLUMNS = (
    'model',
    'intelligence_index',
    'cost_per_task_usd',
    'time_per_task_min',
    'first_answer_token_s',
    'context_window',
)


class _LeaderboardTableParser(HTMLParser):
    """Extract Artificial Analysis leaderboard rows, preserving <button> model names inside <td>."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.in_table = 0
        self.in_cell = False
        self.hidden = 0
        self.rows = []
        self.row = []
        self.cell = []

    def handle_starttag(self, tag, attrs):
        if tag in ('script', 'style', 'svg', 'noscript'):
            self.hidden += 1
            return
        if tag == 'table':
            self.in_table += 1
        elif self.in_table and tag == 'tr':
            self.row = []
        elif self.in_table and tag in ('th', 'td'):
            self.in_cell = True
            self.cell = []

    def handle_endtag(self, tag):
        if tag in ('script', 'style', 'svg', 'noscript'):
            self.hidden = max(0, self.hidden - 1)
            return
        if self.in_table and tag in ('th', 'td'):
            self.in_cell = False
            self.row.append(' '.join(''.join(self.cell).split()))
        elif self.in_table and tag == 'tr' and self.row:
            self.rows.append(self.row)
            self.row = []
        elif tag == 'table':
            self.in_table = max(0, self.in_table - 1)

    def handle_data(self, data):
        if self.in_cell and not self.hidden:
            self.cell.append(data + ' ')


def _clean_model_display(name):
    cleaned = re.sub(r',\s*Default Fallback\b', '', str(name or '')).strip()
    cleaned = re.sub(r'\(\s*Default Fallback\s*\)', '', cleaned).strip()
    cleaned = re.sub(r'\s{2,}', ' ', cleaned)
    return cleaned


def _parse_embedded_models(html):
    """Extract rich model metrics embedded in Artificial Analysis public leaderboard HTML."""
    raw = str(html or '').replace('\\"', '"')
    by_name = {}
    # Scan balanced JSON objects containing "name" and "scores"
    for m in re.finditer(r'\{[^{}]*"id":"[^"]+","release":\{[^{}]*\},"name":"([^"]+)"', raw):
        start = m.start()
        depth = 0
        end = -1
        for i in range(start, min(len(raw), start + 8000)):
            ch = raw[i]
            if ch == '{':
                depth += 1
            elif ch == '}':
                depth -= 1
                if depth == 0:
                    end = i + 1
                    break
        if end < 0:
            continue
        try:
            obj = json.loads(raw[start:end])
        except ValueError:
            continue
        raw_name = str(obj.get('name') or '').strip()
        name = _clean_model_display(raw_name)
        if not name:
            continue
        rel = obj.get('release') if isinstance(obj.get('release'), dict) else {}
        release_slug = str(rel.get('slug') or '').strip() or fold(re.sub(r'\s*\([^)]*\)', '', name))
        scores = obj.get('scores') if isinstance(obj.get('scores'), dict) else {}
        in_p = obj.get('price1mInputTokens')
        out_p = obj.get('price1mOutputTokens')
        blended = (
            round((3.0 * float(in_p) + float(out_p)) / 4.0, 4)
            if isinstance(in_p, (int, float)) and isinstance(out_p, (int, float))
            else None
        )
        spd = obj.get('outputSpeed')
        ttft = obj.get('timeToFirstToken')
        ttfa = obj.get('timeToFirstAnswerToken')
        # Current 2026 coding benchmarks (Artificial Analysis Intelligence Index v5 era):
        # FrontierCode 2.0 (coding / SWE) and Terminal-Bench 4.0 (terminal/agentic coding)
        fc2 = scores.get('frontiercode-2-0')
        tb4 = scores.get('terminalbench-4-0')
        scicode = scores.get('scicode')
        # Legacy older-generation benchmarks (kept strictly separate; never presented as current overall leaders)
        lcb = scores.get('livecodebench')
        tbh = scores.get('terminalbench-hard')
        intel = obj.get('intelligenceIndex')
        entry = {
            'model': name,
            'short_name': _clean_model_display(obj.get('shortName') or ''),
            'release_slug': release_slug,
            'release_name': str(rel.get('name') or ''),
            'deprecated': bool(obj.get('deprecated')),
            'creator': str(obj.get('modelCreatorName') or ''),
            'intelligence_index': round(float(intel), 1) if isinstance(intel, (int, float)) else None,
            'coding_index': None,
            'agentic_index': None,
            'frontiercode_2': round(float(fc2) * 100.0, 1) if isinstance(fc2, (int, float)) else None,
            'terminalbench_4': round(float(tb4) * 100.0, 1) if isinstance(tb4, (int, float)) else None,
            'scicode': round(float(scicode) * 100.0, 1) if isinstance(scicode, (int, float)) else None,
            'livecodebench': round(float(lcb) * 100.0, 1) if isinstance(lcb, (int, float)) else None,
            'terminalbench_hard': round(float(tbh) * 100.0, 1) if isinstance(tbh, (int, float)) else None,
            'output_tokens_per_s': round(float(spd), 1) if isinstance(spd, (int, float)) and float(spd) > 0 else None,
            'ttft_s': round(float(ttft), 2) if isinstance(ttft, (int, float)) and float(ttft) > 0 else None,
            'first_answer_token_s': f'{round(float(ttfa), 2)}' if isinstance(ttfa, (int, float)) and float(ttfa) > 0 else '',
            'price_1m_input_num': float(in_p) if isinstance(in_p, (int, float)) else None,
            'price_1m_output_num': float(out_p) if isinstance(out_p, (int, float)) else None,
            'price_1m_blended_num': blended,
            'price_1m_input_usd': f'${float(in_p):.2f}' if isinstance(in_p, (int, float)) else '',
            'price_1m_output_usd': f'${float(out_p):.2f}' if isinstance(out_p, (int, float)) else '',
            'price_1m_blended_usd': f'${blended:.2f}' if blended is not None else '',
            'context_window': (
                f"{int(obj['contextWindowTokens']) // 1_000_000}M"
                if isinstance(obj.get('contextWindowTokens'), (int, float)) and obj['contextWindowTokens'] >= 1_000_000
                else f"{int(obj['contextWindowTokens']) // 1000}K"
                if isinstance(obj.get('contextWindowTokens'), (int, float)) and obj['contextWindowTokens'] >= 1000
                else ''
            ),
            'is_open_weights': bool(obj.get('isOpenWeights')),
            'is_reasoning': bool(obj.get('isReasoning')),
            'entity_kind': 'model',
        }
        by_name[fold(name)] = entry
        unparen = fold(re.sub(r'\s*\(([^)]+)\)', r' \1', name))
        if unparen:
            by_name.setdefault(unparen, entry)
        if raw_name != name:
            by_name.setdefault(fold(raw_name), entry)
        if entry['short_name']:
            by_name.setdefault(fold(entry['short_name']), entry)
    return by_name


def parse_terminal_bench_html(raw_html):
    """Parse real Terminal-Bench 2.0 agentic coding leaderboard entries."""
    raw = str(raw_html or '').replace('\\"', '"')
    agents = []
    seen = set()
    for m in re.finditer(r'\{"id":"[0-9a-f-]+","leaderboard_id":"[0-9a-f-]+","rank":(\d+),"metadata":\{', raw):
        start = m.start()
        depth = 0
        end = -1
        for i in range(start, min(len(raw), start + 4000)):
            ch = raw[i]
            if ch == '{':
                depth += 1
            elif ch == '}':
                depth -= 1
                if depth == 0:
                    end = i + 1
                    break
        if end < 0:
            continue
        try:
            obj = json.loads(raw[start:end])
        except ValueError:
            continue
        meta = obj.get('metadata') if isinstance(obj.get('metadata'), dict) else {}
        metrics = obj.get('metrics') if isinstance(obj.get('metrics'), dict) else {}
        agent_name = str((meta.get('agent_display') or {}).get('label') or '').strip()
        model_name = str((meta.get('model_display') or {}).get('label') or '').strip()
        acc = metrics.get('accuracy')
        if not agent_name or not model_name or not isinstance(acc, (int, float)):
            continue
        key = (agent_name.casefold(), model_name.casefold(), str(meta.get('reasoning_effort') or '').casefold())
        if key in seen:
            continue
        seen.add(key)
        agents.append({
            'rank': int(obj.get('rank') or len(agents) + 1),
            'agent': agent_name,
            'model': model_name,
            'reasoning_effort': str(meta.get('reasoning_effort') or ''),
            'accuracy': round(float(acc), 2),
            'display_accuracy': str(metrics.get('display_accuracy') or f'{acc:.1f}%').replace('**', ''),
            'date': str(meta.get('date') or meta.get('display_date') or ''),
            'cost_usd': round(float(metrics['total_cost_usd']), 2) if isinstance(metrics.get('total_cost_usd'), (int, float)) else None,
            'entity_kind': 'coding_agent',
        })
    agents.sort(key=lambda x: (-x['accuracy'], x['rank']))
    return agents[:60]


def parse_leaderboard_html(html):
    """Parse structured model metrics from Artificial Analysis public leaderboard HTML."""
    embedded = _parse_embedded_models(html)
    parser = _LeaderboardTableParser()
    parser.feed(str(html or ''))
    header_idx = None
    col_map = {}
    for idx, row in enumerate(parser.rows):
        folded = [fold(c) for c in row]
        if any('model' == c for c in folded) and any('intelligence' in c for c in folded):
            header_idx = idx
            for col_i, label in enumerate(folded):
                if label == 'model':
                    col_map['model'] = col_i
                elif 'intelligence' in label:
                    col_map['intelligence_index'] = col_i
                elif 'cost' in label or 'price' in label:
                    col_map['cost_per_task_usd'] = col_i
                elif 'time per task' in label or 'tokens/s' in label or 'speed' in label:
                    col_map['time_per_task_min'] = col_i
                elif 'first answer' in label or 'latency' in label or 'ttft' in label:
                    col_map['first_answer_token_s'] = col_i
                elif 'context' in label:
                    col_map['context_window'] = col_i
            break
    if header_idx is None or 'model' not in col_map or 'intelligence_index' not in col_map:
        return []
    models = []
    seen = set()
    for row in parser.rows[header_idx + 1:]:
        m_idx = col_map['model']
        if m_idx >= len(row):
            continue
        name = re.sub(r',\s*Default Fallback\b', '', row[m_idx]).strip()
        if not name or name.lower() in seen or len(name) > 120:
            continue
        intel_raw = row[col_map['intelligence_index']] if col_map['intelligence_index'] < len(row) else ''
        if not re.fullmatch(r'\d+(?:\.\d+)?', intel_raw.strip()):
            continue
        seen.add(name.lower())

        def cell(key):
            i = col_map.get(key)
            if i is None or i >= len(row):
                return ''
            val = row[i].strip()
            return '' if val in ('', '--', '-', 'N/A') else val

        base = {
            'model': name,
            'intelligence_index': float(intel_raw) if '.' in intel_raw else int(intel_raw),
            'cost_per_task_usd': cell('cost_per_task_usd'),
            'time_per_task_min': cell('time_per_task_min'),
            'first_answer_token_s': cell('first_answer_token_s'),
            'context_window': cell('context_window'),
            'entity_kind': 'model',
        }
        # Merge rich embedded speed, API pricing, and current coding scores (FrontierCode 2.0 / Terminal-Bench 4.0)
        # Never use loose substring matching (e.g. 'gpt-5' must not collide with 'gpt-5-mini').
        norm_name = fold(re.sub(r'\s*\(([^)]+)\)', r' \1', name))
        emb = embedded.get(fold(name)) or embedded.get(norm_name)
        if not emb:
            base_no_paren = fold(re.sub(r'\s*\([^)]*\)', '', name)).strip()
            exact_base = [v for k, v in embedded.items() if k == base_no_paren]
            if len(exact_base) == 1:
                emb = exact_base[0]
        if emb:
            for k in (
                'creator', 'release_slug', 'release_name', 'deprecated',
                'coding_index', 'agentic_index',
                'frontiercode_2', 'terminalbench_4', 'scicode',
                'livecodebench', 'terminalbench_hard',
                'output_tokens_per_s', 'ttft_s', 'price_1m_input_num', 'price_1m_output_num',
                'price_1m_blended_num', 'price_1m_input_usd', 'price_1m_output_usd',
                'price_1m_blended_usd', 'is_open_weights', 'is_reasoning',
            ):
                if emb.get(k) is not None and emb.get(k) != '':
                    base[k] = emb[k]
                elif k in ('coding_index', 'agentic_index'):
                    base.setdefault(k, None)
        models.append(base)
    # Include all remaining embedded models (speed, pricing, modern coding benchmarks) without losing coverage
    table_names = {fold(m['model']) for m in models}
    seen_emb_ids = set()
    for emb in embedded.values():
        if id(emb) in seen_emb_ids:
            continue
        seen_emb_ids.add(id(emb))
        fn = fold(emb['model'])
        if fn in table_names:
            continue
        if (emb.get('frontiercode_2') is not None or emb.get('terminalbench_4') is not None
                or emb.get('output_tokens_per_s') is not None or emb.get('intelligence_index') is not None
                or emb.get('price_1m_blended_num') is not None):
            table_names.add(fn)
            models.append(emb)
    return models


def parse_free_api_payload(payload):
    """Parse documented Artificial Analysis V2 Free Data API JSON response."""
    if not isinstance(payload, dict) or not isinstance(payload.get('data'), list):
        raise ValueError('Artificial Analysis API yanıt biçimi geçersiz.')
    models = []
    for item in payload['data'][:300]:
        if not isinstance(item, dict):
            continue
        name = str(item.get('name') or item.get('slug') or '').strip()
        if not name:
            continue
        evals = item.get('evaluations') if isinstance(item.get('evaluations'), dict) else {}
        pricing = item.get('pricing') if isinstance(item.get('pricing'), dict) else {}
        intel = evals.get('artificial_analysis_intelligence_index')
        coding = evals.get('artificial_analysis_coding_index')
        agentic = evals.get('artificial_analysis_agentic_index')
        math_idx = evals.get('artificial_analysis_math_index')
        perf_v3 = item.get('performance_v3') if isinstance(item.get('performance_v3'), dict) else {}
        speed = item.get('median_output_tokens_per_second') or perf_v3.get('mean_output_tokens_per_second')
        ttft = (
            item.get('median_time_to_first_token_seconds')
            or item.get('median_time_to_first_answer_token')
            or perf_v3.get('median_time_to_first_token_seconds')
        )
        blended_price = pricing.get('price_1m_blended_3_to_1')
        input_price = pricing.get('price_1m_input_tokens')
        output_price = pricing.get('price_1m_output_tokens')
        if blended_price is None and isinstance(input_price, (int, float)) and isinstance(output_price, (int, float)):
            blended_price = round((3.0 * float(input_price) + float(output_price)) / 4.0, 4)
        # Never interpret null/missing Coding or Agentic Index as 0.
        models.append({
            'id': str(item.get('id') or ''),
            'model': name,
            'creator': str((item.get('model_creator') or {}).get('name') or '') if isinstance(item.get('model_creator'), dict) else '',
            'intelligence_index': intel if isinstance(intel, (int, float)) else None,
            'coding_index': coding if isinstance(coding, (int, float)) else None,
            'agentic_index': agentic if isinstance(agentic, (int, float)) else None,
            'math_index': math_idx if isinstance(math_idx, (int, float)) else None,
            'output_tokens_per_s': round(float(speed), 1) if isinstance(speed, (int, float)) and float(speed) > 0 else None,
            'ttft_s': round(float(ttft), 2) if isinstance(ttft, (int, float)) and float(ttft) > 0 else None,
            'first_answer_token_s': str(round(float(ttft), 2)) if isinstance(ttft, (int, float)) else '',
            'price_1m_blended_num': float(blended_price) if isinstance(blended_price, (int, float)) else None,
            'price_1m_input_num': float(input_price) if isinstance(input_price, (int, float)) else None,
            'price_1m_output_num': float(output_price) if isinstance(output_price, (int, float)) else None,
            'price_1m_blended_usd': f'${blended_price}' if isinstance(blended_price, (int, float)) else '',
            'price_1m_input_usd': f'${input_price}' if isinstance(input_price, (int, float)) else '',
            'price_1m_output_usd': f'${output_price}' if isinstance(output_price, (int, float)) else '',
            'entity_kind': 'model',
        })
    return models


def _fetch_free_api_json(api_key, timeout=8):
    conn = PinnedHTTPS('artificialanalysis.ai', timeout=timeout, context=ssl.create_default_context())
    try:
        conn.request('GET', '/api/v2/language/models/free', headers={
            'User-Agent': 'YaverLinux/0.3 (user initiated read-only research)',
            'Accept': 'application/json',
            'x-api-key': api_key,
        })
        resp = conn.getresponse()
        raw = resp.read(1_500_000 + 1)
        if len(raw) > 1_500_000:
            raise ValueError('Artificial Analysis API yanıtı boyut sınırını aştı.')
        return resp.status, dict((k.lower(), v) for k, v in resp.getheaders()), raw
    finally:
        conn.close()


def _snapshot_is_current_schema(stored, *, check_disk_modern=True):
    """Return True only if a cached AI model snapshot matches the current schema and is not legacy-only."""
    if not isinstance(stored, dict) or not stored.get('models'):
        return False
    if stored.get('schema_version') != AI_MODELS_SCHEMA_VERSION:
        return False
    if check_disk_modern and stored.get('mode') == 'public_leaderboard':
        # Guard against poisoned or pre-migration snapshots that contain only legacy coding scores
        has_modern = any(
            isinstance(m.get('frontiercode_2'), (int, float)) or isinstance(m.get('terminalbench_4'), (int, float))
            for m in stored['models']
        )
        has_legacy = any(
            isinstance(m.get('terminalbench_hard'), (int, float)) or isinstance(m.get('livecodebench'), (int, float))
            for m in stored['models']
        )
        if has_legacy and not has_modern:
            return False
    return True


class ArtificialAnalysisAdapter:
    """Read-only adapter with schema-versioned cache, safe optional API key support, and public fallback."""

    def __init__(self, *, cache=None, doc_reader=None, api_fetcher=None, secret_getter=None, clock=time.monotonic):
        self.cache = SHARED_CACHE if cache is None else cache
        self.doc_reader = doc_reader or (lambda url: read_document(url, fetch=lambda u: request(u, limit=2_000_000, timeout=8)))
        self.api_fetcher = api_fetcher or _fetch_free_api_json
        self.secret_getter = secret_getter
        self.clock = clock

    def _get_api_key(self):
        if self.secret_getter is not None:
            return self.secret_getter() or ''
        try:
            from ..credentials import SecretStore
            return SecretStore().get('artificial-analysis')
        except Exception:
            return ''

    def fetch_models(self, *, force=False, allow_api=True, disk_cache=None):
        """Return dict with models, source_url, mode ('free_api'|'public_leaderboard'), server_quota, local_requests."""
        global _API_RETRY_AFTER, _LOCAL_FREE_API_CALLS, _LAST_SERVER_QUOTA
        if disk_cache is not None and not force:
            stored, disk_age = disk_cache.get('ai_models', 'snapshot', AI_MODELS_MAX_AGE)
            if _snapshot_is_current_schema(stored):
                return dict(stored, cached=True, cache_age_seconds=round(disk_age, 1))
        cached, age = self.cache.get(('aa', 'models'), 'benchmark_table', force=force)
        if cached is not None and _snapshot_is_current_schema(cached, check_disk_modern=False):
            cached['cache_age_seconds'] = age
            cached['cached'] = True
            return cached

        retrieved = datetime.now(timezone.utc).astimezone(TURKEY_TZ).isoformat(timespec='seconds')
        api_status = 'not_configured'
        server_quota = dict(_LAST_SERVER_QUOTA)
        if allow_api:
            key = self._get_api_key()
            if key:
                if self.clock() < _API_RETRY_AFTER:
                    api_status = 'cooldown'
                else:
                    try:
                        _LOCAL_FREE_API_CALLS += 1
                        status, hdrs, raw = self.api_fetcher(key)
                        if isinstance(hdrs, dict):
                            q = {}
                            for hk, lk in (
                                ('x-ratelimit-limit', 'limit'),
                                ('x-ratelimit-remaining', 'remaining'),
                                ('x-ratelimit-reset', 'reset'),
                                ('retry-after', 'retry_after'),
                            ):
                                if hdrs.get(hk):
                                    q[lk] = str(hdrs[hk])
                            if q:
                                _LAST_SERVER_QUOTA = q
                                server_quota = dict(q)
                        if status == 200:
                            models = parse_free_api_payload(json.loads(raw.decode('utf-8')))
                            if models:
                                data = dict(
                                    schema_version=AI_MODELS_SCHEMA_VERSION,
                                    models=models,
                                    source_url=FREE_API_URL,
                                    display_url=LEADERBOARD_URL,
                                    mode='free_api',
                                    api_status='ok',
                                    server_quota=server_quota,
                                    local_requests=_LOCAL_FREE_API_CALLS,
                                    retrieved=retrieved,
                                    cached=False,
                                    cache_age_seconds=0.0,
                                    attribution=ATTRIBUTION,
                                )
                                self.cache.set(('aa', 'models'), data)
                                return data
                            api_status = 'empty'
                        elif status == 401:
                            api_status = 'invalid_key'
                            _API_RETRY_AFTER = self.clock() + 300
                        elif status == 403:
                            api_status = 'tier_restricted'
                            _API_RETRY_AFTER = self.clock() + 300
                        elif status == 429:
                            api_status = 'rate_limited'
                            retry_s = int(server_quota.get('retry_after', 600)) if str(server_quota.get('retry_after', '')).isdigit() else 600
                            _API_RETRY_AFTER = self.clock() + max(300, min(retry_s, 3600))
                        elif status == 410:
                            api_status = 'retired_endpoint'
                            _API_RETRY_AFTER = self.clock() + 600
                        else:
                            api_status = f'http_{status}'
                    except (ValueError, OSError, HTTPException):
                        api_status = 'network_error'

        # Public leaderboard fallback (robots.txt Allow: /, 0 API key, 0 search calls)
        doc = self.doc_reader(LEADERBOARD_URL)
        models = parse_leaderboard_html(doc['text'])
        if not models:
            raise ValueError('Artificial Analysis liderlik tablosundan geçerli model verisi ayrıştırılamadı.')
        data = dict(
            schema_version=AI_MODELS_SCHEMA_VERSION,
            models=models,
            source_url=doc['url'],
            display_url=LEADERBOARD_URL,
            mode='public_leaderboard',
            api_status=api_status,
            server_quota=server_quota,
            local_requests=_LOCAL_FREE_API_CALLS,
            retrieved=doc.get('retrieved') or retrieved,
            cached=False,
            cache_age_seconds=0.0,
            attribution=ATTRIBUTION,
        )
        self.cache.set(('aa', 'models'), data)
        return data

    def fetch_coding_agents(self, *, force=False):
        """Fetch public Terminal-Bench 2.0 coding agent leaderboard (separate from standalone LLMs)."""
        cached, _ = self.cache.get(('tbench', 'agents'), 'benchmark_table', force=force)
        if cached is not None:
            return cached
        try:
            doc = self.doc_reader(TBENCH_URL)
            agents = parse_terminal_bench_html(doc.get('text', ''))
            if agents:
                self.cache.set(('tbench', 'agents'), agents)
            return agents
        except (ValueError, OSError, HTTPException):
            return []

    def fetch_snapshot(self, *, disk_cache=None, force=False, allow_api=True):
        """Fetch & persist combined AI model + coding agent snapshot with non-destructive schema migration."""
        stored = None
        if disk_cache is not None:
            stored, age = disk_cache.get('ai_models', 'snapshot', AI_MODELS_MAX_AGE)
            if (not force and _snapshot_is_current_schema(stored)
                    and (stored.get('coding_agents') or age < 600)):
                return dict(stored, cached=True, cache_age_seconds=round(age, 1))
        data = self.fetch_models(force=force, allow_api=allow_api, disk_cache=None)
        agents = self.fetch_coding_agents(force=force)
        agents_retrieved = datetime.now(timezone.utc).isoformat(timespec='seconds') if agents else ''
        if not agents and _snapshot_is_current_schema(stored) and stored.get('coding_agents_retrieved'):
            try:
                old_stamp = datetime.fromisoformat(stored['coding_agents_retrieved'])
                old_age = (datetime.now(timezone.utc) - old_stamp).total_seconds()
            except (ValueError, TypeError):
                old_age = -1
            if 0 <= old_age <= AI_MODELS_MAX_AGE:
                agents = stored.get('coding_agents') or []
                agents_retrieved = stored['coding_agents_retrieved']
        snap = dict(
            data,
            schema_version=AI_MODELS_SCHEMA_VERSION,
            coding_agents=agents,
            coding_agents_retrieved=agents_retrieved,
            coding_agents_url=TBENCH_URL if agents else '',
            total_models_indexed=len(data['models']),
            modern_coding_models=sum(
                1 for m in data['models']
                if isinstance(m.get('frontiercode_2'), (int, float)) or isinstance(m.get('terminalbench_4'), (int, float))
            ),
        )
        if disk_cache is not None:
            # Persist full non-truncated model catalog (up to 400 compact models) so modern models are never silently dropped
            compact_models = [
                {k: v for k, v in m.items() if v is not None and v != ''}
                for m in snap['models'][:400]
            ]
            disk_cache.put(
                'ai_models',
                'snapshot',
                dict(snap, models=compact_models, coding_agents=agents[:60]),
            )
        return snap

    def build_evidence_page(self, query, options=(), *, force=False, top_n=12):
        """Convert live/cached Artificial Analysis metrics into a standard Yaver evidence page."""
        data = self.fetch_models(force=force)
        models = data['models']
        q_fold = fold(query)
        family_tokens = []
        for opt in options:
            tok = fold(opt).strip()
            if tok and tok not in family_tokens:
                family_tokens.append(tok)
        if not family_tokens:
            for fam in ('claude', 'gpt', 'openai', 'gemini', 'deepseek', 'llama', 'qwen', 'grok', 'mistral', 'kimi'):
                if re.search(r'\b' + re.escape(fam) + r'\b', q_fold):
                    family_tokens.append('gpt' if fam == 'openai' else fam)

        coding_query = bool(re.search(
            r'\b(?:kod\w*|yazilim\w*|programla\w*|coding|programming|code|swe[- ]?bench|pass@\d+)\b',
            q_fold,
        ))
        has_coding_index = any(m.get('coding_index') is not None for m in models)
        coding_missing = coding_query and not has_coding_index

        rank_field = 'coding_index' if (coding_query and has_coding_index) else 'intelligence_index'
        ranked = sorted(
            models,
            key=lambda m: (
                isinstance(m.get(rank_field), (int, float)),
                float(m[rank_field]) if isinstance(m.get(rank_field), (int, float)) else -1.0,
                float(m['intelligence_index']) if isinstance(m.get('intelligence_index'), (int, float)) else -1.0,
            ),
            reverse=True,
        )
        selected = []
        if family_tokens:
            # Ensure balanced top representatives per requested family before general top rows.
            per_family = max(3, top_n // max(1, len(family_tokens)))
            for tok in family_tokens:
                matches = [m for m in ranked if tok in fold(m['model']) or tok in fold(m.get('creator', ''))]
                for m in matches[:per_family]:
                    if m not in selected:
                        selected.append(m)
            for m in ranked[:4]:
                if m not in selected and len(selected) < top_n:
                    selected.append(m)
        else:
            selected = ranked[:top_n]

        lines = [
            f'Artificial Analysis — Independent LLM Benchmark Leaderboard ({ATTRIBUTION})',
            f'Access mode: {data["mode"]} | Retrieved: {data["retrieved"]} | Total models indexed: {len(models)}.',
            'Scope note: These figures measure standalone language model (LLM) performance under Artificial Analysis Intelligence Index, cost per task, time per task, and latency methodology. They are NOT a universal single ranking and are separate from agentic harness benchmarks (e.g. AA-Briefcase, APEX-Agents, Terminal-Bench Hard).',
        ]
        if coding_missing:
            lines.append(
                'Coding scope note: Coding Index / özel kodlama benchmark verisi bu erişim modunda (public_leaderboard) mevcut değildir; '
                'aşağıdaki Artificial Analysis Intelligence Index genel zekâ ölçümüdür ve kodlama sıralaması olarak sunulmamalıdır. '
                'Doğrudan kodlama karşılaştırması için ayrı kodlama benchmark kanıtı veya ücretsiz Artificial Analysis V2 API anahtarı gerekir.'
            )
        lines.append('Model | Intelligence Index | Cost per Task USD | Time per Task (min) | First Answer Token (s) | Context Window')
        for m in selected:
            intel = str(m['intelligence_index']) if m.get('intelligence_index') is not None else 'N/A'
            cost = m.get('cost_per_task_usd') or m.get('price_1m_blended_usd') or 'N/A'
            speed = (f"{m['output_tokens_per_s']} tok/s" if m.get('output_tokens_per_s') is not None
                     else m.get('time_per_task_min') or 'N/A')
            ttft = m.get('first_answer_token_s') or 'N/A'
            ctx = m.get('context_window') or 'N/A'
            coding_extra = f" | Coding Index: {m['coding_index']}" if m.get('coding_index') is not None else ''
            lines.append(f"{m['model']} | {intel} | {cost} | {speed} | {ttft} | {ctx}{coding_extra}")

        return {
            'url': data['display_url'],
            'title': 'Artificial Analysis — Independent LLM Leaderboard (Intelligence, Price, Speed, Latency)',
            'text': '\n'.join(lines),
            'published': data['retrieved'][:10],
            'retrieved': data['retrieved'],
            'provenance': 'page_read',
            'live_reference_read': True,
            'untrusted': True,
            'snippet_only': False,
            'adapter': 'artificial_analysis',
            'adapter_mode': data['mode'],
            'api_status': data['api_status'],
            'cached': bool(data.get('cached')),
            'cache_age_seconds': data['cache_age_seconds'],
            'models_count': len(models),
            'has_coding_index': has_coding_index,
            'coding_query_missing_metric': coding_missing,
        }


def classify_ai_benchmark_query(query):
    """Identify unambiguous AI model / coding-agent benchmark questions answerable directly from cached AA + Terminal-Bench data."""
    q = fold(str(query or '')).strip(' ?!.,')
    if not q:
        return None
    # Coding agent comparison (Codex vs Claude Code etc.) — separate from standalone LLMs
    has_agent_pair = (
        re.search(r'\b(?:codex|claude\s+code|cursor|aider|cline|windsurf|opencode)\b', q)
        and re.search(r'\b(?:mi|mu|vs\.?|versus|karsilastir|kiyas|daha\s+iyi|hangisi)\b', q)
    )
    if has_agent_pair and ('claude code' in q or ('codex' in q and any(x in q for x in ('claude', 'cursor', 'aider', 'cline')))):
        opts = []
        for cand, label in (('codex', 'Codex'), ('claude code', 'Claude Code'), ('cursor', 'Cursor'), ('aider', 'Aider'), ('opencode', 'OpenCode')):
            if cand in q and label not in opts:
                opts.append(label)
        return {'kind': 'coding_agents_compare', 'options': opts or ['Codex', 'Claude Code']}

    if re.fullmatch(r'(?:guncel\s+)?(?:yapay\s*zeka\s+|ai\s+|model\s+)?benchmark\s+sonuc\w*\s*(?:goster|listele|ne|nedir)?', q):
        return {'kind': 'benchmark_table', 'options': []}

    has_ai_subject = bool(re.search(
        r'\b(?:yapay\s*zeka\w*|ai\b|llm\w*|model\w*|gemini|claude|gpt|openai|deepseek|qwen|llama|grok|kimi)\b', q
    ))
    if not has_ai_subject:
        return None

    # Pairwise model family comparison ("gemini mi claude mu", "gemini mi claude mu kodlamada daha iyi")
    fams = []
    ordered_families = []
    for tok, lbl in (
        ('gemini', 'Gemini'), ('claude', 'Claude'), ('gpt', 'GPT'), ('openai', 'GPT'),
        ('deepseek', 'DeepSeek'), ('qwen', 'Qwen'), ('grok', 'Grok'), ('llama', 'Llama'), ('kimi', 'Kimi'),
    ):
        if match := re.search(r'\b' + tok + r'\b', q):
            ordered_families.append((match.start(), lbl))
    fams = list(dict.fromkeys(label for _, label in sorted(ordered_families)))
    if len(fams) >= 2 and re.search(r'\b(?:limit\w*|kota\w*|kullanim\s+limit\w*|kullanim\s+hakk\w*|mesaj\s+hakk\w*)\b', q):
        return {'kind': 'followup_limits', 'options': fams, 'followup': False}
    if len(fams) >= 2 and re.search(r'\b(?:mi|mu|vs\.?|versus|karsilastir|kiyas|daha\s+iyi|hangisi|kod\w*|yazilim\w*)\b', q):
        coding_focus = bool(re.search(r'\b(?:kod\w*|yazilim\w*|programla\w*|coding)\b', q))
        return {'kind': 'coding_models_compare', 'options': fams, 'coding_focus': coding_focus}

    if re.search(r'\b(?:kod\w*|yazilim\w*|programla\w*|coding)\b', q) and re.search(r'\b(?:en\s+iyi|hangi\w*|lider|sirala)\b', q):
        return {'kind': 'best_coding', 'options': fams}
    if re.search(r'\b(?:en\s+zeki|en\s+akilli|zeka\s+sirala|intelligence\s+index)\b', q):
        return {'kind': 'smartest', 'options': fams}
    if re.search(r'\b(?:en\s+hizli|daha\s+hizli|hiz\s+sirala|token/s|tokens/s|gecikme)\b', q):
        return {'kind': 'fastest', 'options': fams}
    if re.search(r'\b(?:fiyat\s*[/ -]*performans|maliyet\s+performans)\b', q):
        return {'kind': 'value', 'options': fams}
    if re.search(r'\b(?:en\s+ucuz|daha\s+ucuz|en\s+ekonomik|fiyat\w*\s+ne\s+kadar)\b', q):
        return {'kind': 'cheapest', 'options': fams}
    if re.search(r'\b(?:benchmark\w*|kiyaslama\s+sonuc\w*|puan\w*|skor\w*|liderlik\s+tablo\w*)\b', q) and re.search(r'\b(?:goster|ne|nedir|sonuc\w*|listele|sirala)\b', q):
        return {'kind': 'benchmark_table', 'options': fams}
    if re.search(r'\b(?:en\s+iyi|hangi\s+yapay\s*zeka|hangi\s+ai|hangi\s+model\s+(?:en\s+iyi|daha\s+iyi))\b', q):
        return {'kind': 'overall_best', 'options': fams}
    return None


_NON_AI_TOPIC_RE = re.compile(
    r'\b(?:cachyos|fedora|ubuntu|arch|debian|linux|windows|macos|steam|oyun\w*|'
    r'ekran\s+kart\w*|gpu|islemci\w*|cpu|amd|intel|nvidia|ram|disk|ssd|hdd|'
    r'hava\s+durum\w*|haber\w*|gundem\w*|dolar|euro|altin|borsa|bist|kripto|bitcoin|'
    r'firefox|chrome|brave|vlc|discord|restic|borgbackup|bilim\w*)\b'
)

_FAMILY_TOKENS = (
    ('gemini', 'Gemini'), ('claude', 'Claude'), ('gpt', 'GPT'), ('openai', 'GPT'),
    ('deepseek', 'DeepSeek'), ('qwen', 'Qwen'), ('grok', 'Grok'), ('llama', 'Llama'), ('kimi', 'Kimi'),
)


def classify_ai_benchmark_followup(query, prev_context):
    """Resolve short conversational follow-ups strictly against prior AI benchmark context."""
    if not isinstance(prev_context, dict) or not (prev_context.get('models') or prev_context.get('families')):
        return None
    q = fold(str(query or '')).strip(' ?!.,')
    if not q or len(q) > 120:
        return None
    if _NON_AI_TOPIC_RE.search(q):
        return None

    # Single-family comparison follow-up: e.g. "gemini ile karşılaştır"
    fams = []
    for tok, lbl in _FAMILY_TOKENS:
        if re.search(r'\b' + tok + r'\b', q) and lbl not in fams:
            fams.append(lbl)
    if fams and re.search(r'\b(?:karsilastir\w*|kiyas\w*|ile\s+fark\w*|nasil\s+kalir|peki\s+' + fold(fams[0]) + r')\b', q):
        combined = list(dict.fromkeys([*(prev_context.get('families') or ()), *fams]))
        if len(combined) >= 2:
            return {
                'kind': 'coding_models_compare',
                'options': combined,
                'coding_focus': bool(prev_context.get('coding_focus', False)),
                'followup': True,
            }

    if re.search(r'\b(?:benchmark\w*|sonuc\w*|puan\w*|skor\w*|tablo\w*|baglam\w*|context)\b', q) and (
        re.search(r'\b(?:ne|nedir|neler|goster|listele|ver|yaz|at|kac|ne\s+kadar)\b', q)
        or q in ('benchmark sonuclari', 'benchmarklar', 'skorlar', 'puanlar')
    ):
        return {'kind': 'followup_benchmarks', 'options': fams, 'followup': True}

    if re.search(r'\b(?:hizli|hiz\w*|gecikme|ttft|token/s)\b', q) and re.search(r'\b(?:hangisi|daha|en|ne|nedir|nasil|karsilastir|sirala)\b', q):
        return {'kind': 'followup_speed', 'options': fams, 'followup': True}

    if re.search(r'\b(?:fiyat\s*[/ -]*performans|maliyet\s+performans)\b', q):
        return {'kind': 'followup_value', 'options': fams, 'followup': True}

    if re.search(r'\b(?:limit\w*|kota\w*|kullanim\s+hakk\w*|kullanim\s+limit\w*|mesaj\s+hakk\w*|baglam\s+pencere\w*|context\s+window)\b', q):
        return {'kind': 'followup_limits', 'options': fams, 'followup': True}

    if re.search(r'\b(?:fiyat\w*|ucuz|maliyet\w*|ucret\w*|ekonomik|pahali)\b', q) and re.search(r'\b(?:hangisi|daha|en|ne\s+kadar|ne|nedir|neler|nasil|kac)\b', q):
        return {'kind': 'followup_price', 'options': fams, 'followup': True}

    return None


def _fmt_price(m):
    """Format 1M token API pricing ONLY; never mix task-level benchmark cost into token price columns."""
    if m.get('price_1m_input_usd') and m.get('price_1m_output_usd') and m.get('price_1m_blended_usd'):
        return f"{m['price_1m_blended_usd']} (G:{m['price_1m_input_usd']} / Ç:{m['price_1m_output_usd']})"
    if m.get('price_1m_blended_usd'):
        return f"{m['price_1m_blended_usd']} karma"
    return '—'


def _fmt_task_cost(m):
    """Format benchmark cost-per-task separately from 1M token API pricing."""
    return str(m.get('cost_per_task_usd') or '—')


def _fmt_speed(m):
    """Format output throughput in tok/sn ONLY; never mix min/task into throughput columns."""
    if isinstance(m.get('output_tokens_per_s'), (int, float)) and m['output_tokens_per_s'] > 0:
        return f"{m['output_tokens_per_s']:.1f} tok/sn"
    return '—'


def _fmt_latency(m):
    if isinstance(m.get('ttft_s'), (int, float)) and m['ttft_s'] > 0:
        return f"{m['ttft_s']:.2f} sn"
    if m.get('first_answer_token_s'):
        return f"{m['first_answer_token_s']} sn"
    return '—'


def _release_key(m):
    slug = str(m.get('release_slug') or '').strip()
    if slug:
        return re.sub(r'[^a-z0-9]+', '-', fold(slug)).strip('-')
    base = re.sub(r'\s*\([^)]*\)', '', str(m.get('model') or ''))
    base = re.sub(r'\b(?:max|xhigh|high|medium|low|minimal|adaptive|reasoning|non-reasoning|default|fallback)\b', '', base, flags=re.I)
    return re.sub(r'[^a-z0-9]+', '-', fold(base)).strip('-')


def _dedup_releases(models, limit=6):
    """Keep the richest/highest-ranked variant per model release (prefer embedded API-priced/speed rows)."""
    # Group by release_key while preserving rank order, preferring rows with output_tokens_per_s/API price
    best_by_key = {}
    order = []
    for idx, m in enumerate(models):
        rk = _release_key(m)
        if not rk:
            continue
        has_rich = bool(m.get('output_tokens_per_s') and m.get('price_1m_blended_usd'))
        if rk not in best_by_key:
            best_by_key[rk] = (m, has_rich, idx)
            order.append(rk)
        else:
            prev_m, prev_rich, prev_idx = best_by_key[rk]
            # Upgrade HTML-table-only duplicate to embedded rich row if scores are within 1.5 points
            if has_rich and not prev_rich:
                pi = float(prev_m.get('intelligence_index') or 0)
                ci = float(m.get('intelligence_index') or 0)
                if abs(pi - ci) <= 1.5:
                    best_by_key[rk] = (m, has_rich, prev_idx)
    return [best_by_key[rk][0] for rk in order[:limit]]


def _fmt_pct(val):
    if not isinstance(val, (int, float)):
        return '—'
    return f"%{val:.1f}".replace('.', ',')


def _cost_quality_frontier(models, cost):
    """Keep measured choices for which no cheaper option has a higher score."""
    eligible = [m for m in models if isinstance(m.get(cost), (int, float)) and m[cost] >= 0
                and isinstance(m.get('intelligence_index'), (int, float))]
    ranked = sorted(eligible, key=lambda m: (m[cost], -m['intelligence_index']))
    frontier = []
    best_score = -float('inf')
    for m in ranked:
        if m['intelligence_index'] > best_score:
            best_score = m['intelligence_index']
            frontier.append(m)
        elif (frontier and (m[cost], m['intelligence_index']) ==
              (frontier[-1][cost], frontier[-1]['intelligence_index'])):
            frontier.append(m)
    return frontier


def _detect_families(models):
    fams = []
    for m in models:
        text = fold(str(m.get('model') or '') + ' ' + str(m.get('creator') or ''))
        for tok, lbl in _FAMILY_TOKENS:
            if re.search(r'(?<!\w)' + tok + r'(?!\w)', text) and lbl not in fams:
                fams.append(lbl)
    return fams


def direct_ai_benchmark_answer(query, snapshot, *, intent=None, context=None, subscription_limits=None):
    """Build a crisp, verified, zero-model-call Turkish answer from Artificial Analysis + Terminal-Bench 2.0
    (and live official subscription limit documentation when answering usage-limit questions).
    """
    intent = intent or classify_ai_benchmark_query(query) or classify_ai_benchmark_followup(query, context)
    if not intent or not snapshot or not snapshot.get('models'):
        return None
    all_models = snapshot['models']
    active_models = [m for m in all_models if not m.get('deprecated')] or all_models
    agents = snapshot.get('coding_agents') or []
    kind = intent['kind']
    opts = intent.get('options') or []
    previous_agent_context = ((context or {}).get('entity_type') == 'agent' or
                              (context or {}).get('kind') == 'coding_agents_compare')
    agent_context = kind == 'coding_agents_compare' or (kind.startswith('followup_') and previous_agent_context)
    retrieved = str(snapshot.get('retrieved') or '')[:16].replace('T', ' ')
    sources = [{
        'url': snapshot.get('display_url') or LEADERBOARD_URL,
        'title': 'Artificial Analysis — Independent LLM Leaderboard',
        'published': '',
        'retrieved': snapshot.get('retrieved') or '',
        'provenance': 'page_read',
        'verification': 'Yerel bilgi deposu / Artificial Analysis doğrudan doğrulama',
    }]
    if agents and (agent_context or kind in ('best_coding', 'coding_models_compare', 'overall_best', 'benchmark_table')):
        sources.append({
            'url': snapshot.get('coding_agents_url') or TBENCH_URL,
            'title': 'Terminal-Bench 2.0 — Agentic Coding Leaderboard',
            'published': '',
            'retrieved': snapshot.get('coding_agents_retrieved') or '',
            'provenance': 'page_read',
            'verification': 'Terminal-Bench 2.0 herkese açık kodlama ajanı sıralaması',
        })

    def _matches_family(m, fam):
        f = fold(fam)
        return bool(re.search(r'(?<!\w)' + re.escape(f) + r'(?!\w)', fold(m.get('model', ''))))

    def _context_models():
        if agent_context:
            return []
        prev_names = [fold(n) for n in ((context or {}).get('models') or []) if n]
        matched = []
        if prev_names:
            by_fold = {fold(m.get('model', '')): m for m in active_models}
            for pn in prev_names:
                m = by_fold.get(pn)
                if m and m not in matched:
                    matched.append(m)
        if not prev_names and (context or {}).get('families'):
            for fam in context.get('families') or ():
                fam_rows = [m for m in active_models if _matches_family(m, fam)]
                fam_rows.sort(key=lambda m: float(m.get('intelligence_index') or -1.0), reverse=True)
                for m in _dedup_releases(fam_rows, limit=2):
                    if m not in matched:
                        matched.append(m)
        return matched

    shown_models = []
    outcome = 'verified'
    coding_focus_out = bool(intent.get('coding_focus', False) or (context or {}).get('coding_focus', False))
    lines = []
    if kind == 'overall_best':
        intel_all = sorted(
            [m for m in active_models if isinstance(m.get('intelligence_index'), (int, float))],
            key=lambda m: -float(m['intelligence_index']),
        )
        top_intel = _dedup_releases(intel_all, limit=6)
        if not top_intel:
            return None
        shown_models = list(top_intel)
        coding_focus_out = False
        fc_pool = [m for m in active_models if isinstance(m.get('frontiercode_2'), (int, float))]
        tb_pool = [m for m in active_models if isinstance(m.get('terminalbench_4'), (int, float))]
        spd_pool = [m for m in active_models if isinstance(m.get('output_tokens_per_s'), (int, float)) and m['output_tokens_per_s'] > 0]
        top_fc = max(fc_pool, key=lambda m: float(m['frontiercode_2'])) if fc_pool else None
        top_tb = max(tb_pool, key=lambda m: float(m['terminalbench_4'])) if tb_pool else None
        top_spd = max(spd_pool, key=lambda m: float(m['output_tokens_per_s'])) if spd_pool else None

        lines.append('## 🤖 Güncel en iyi yapay zekâ modelleri (Artificial Analysis)')
        lines.append('')
        lines.append('Tek bir kıyaslamaya göre her iş için tek bir “en iyi” model yoktur; seçim kullanım amacına (genel muhakeme, kodlama, hız veya maliyet) göre değişir.')
        lines.append('')
        lines.append('| Model | Zekâ Endeksi | FrontierCode 2.0 | Terminal-Bench 4.0 | Çıktı Hızı | 1M Token Karma Fiyat (3:1) | Bağlam |')
        lines.append('| --- | ---: | ---: | ---: | ---: | ---: | ---: |')
        for m in top_intel:
            lines.append(
                f"| **{m['model']}** | **{m['intelligence_index']}** | {_fmt_pct(m.get('frontiercode_2'))} | {_fmt_pct(m.get('terminalbench_4'))} | {_fmt_speed(m)} | {_fmt_price(m)} | {m.get('context_window') or '—'} |"
            )
        lines.append('')
        bullets = [f"- **Genel akıl yürütme (Zekâ Endeksi):** **{top_intel[0]['model']}** ({top_intel[0]['intelligence_index']} puan) ilk sırada."]
        if top_fc:
            fc_note = f"- **Kodlama (FrontierCode 2.0):** **{top_fc['model']}** ({_fmt_pct(top_fc.get('frontiercode_2'))})"
            if top_tb and top_tb['model'] != top_fc['model']:
                fc_note += f"; terminal odaklı kodlamada (Terminal-Bench 4.0) **{top_tb['model']}** ({_fmt_pct(top_tb.get('terminalbench_4'))}) öne çıkıyor."
            else:
                fc_note += ' öne çıkıyor.'
            bullets.append(fc_note)
        if top_spd:
            bullets.append(f"- **Ham çıktı hızı:** **{top_spd['model']}** ({top_spd['output_tokens_per_s']:.1f} tok/sn).")
        lines.extend(bullets)
        lines.append('')
        lines.append(f"Veri çekilme: {retrieved or 'güncel'} (Artificial Analysis kamuya açık liderlik tablosu). İstersen hız, fiyat, kodlama veya belirli iki modelin karşılaştırmasını sorabilirsin.")

    elif kind == 'benchmark_table':
        intel_all = sorted(
            [m for m in active_models if isinstance(m.get('intelligence_index'), (int, float))],
            key=lambda m: -float(m['intelligence_index']),
        )
        ranked = _dedup_releases(intel_all, limit=8)
        if not ranked:
            return None
        shown_models = list(ranked)
        lines.append('## 📊 Güncel yapay zekâ benchmark sonuçları (Artificial Analysis)')
        lines.append('')
        lines.append('*Sıralama ölçütü: Artificial Analysis Zekâ Endeksi (azalan); güncel kodlama testleri (FrontierCode 2.0, Terminal-Bench 4.0), hız, gecikme ve 1M token API fiyatları birlikte gösterilir.*')
        lines.append('')
        lines.append('| Model | Zekâ Endeksi | FrontierCode 2.0 | Terminal-Bench 4.0 | Çıktı Hızı | İlk Yanıt (Düşünme Dâhil) | 1M Token Karma Fiyat (3:1) | Bağlam |')
        lines.append('| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |')
        for m in ranked:
            lines.append(
                f"| **{m['model']}** | **{m['intelligence_index']}** | {_fmt_pct(m.get('frontiercode_2'))} | {_fmt_pct(m.get('terminalbench_4'))} | {_fmt_speed(m)} | {_fmt_latency(m)} | {_fmt_price(m)} | {m.get('context_window') or '—'} |"
            )
        lines.append('')
        lines.append(
            f"Not: Düşünme (reasoning) modellerinde “İlk Yanıt (Düşünme Dâhil)” süresi, modelin görünür ilk yanıt tokenını üretmeden önceki iç akıl yürütme süresini de içerir; çıktı hızı (tok/sn) yanıt başladıktan sonraki üretim hızıdır. Veri çekilme: {retrieved or 'güncel'} (Artificial Analysis; tekil dil modelleri, kodlama ajanlarından ayrı ölçülür)."
        )

    elif kind == 'cheapest':
        priced = [
            m for m in active_models
            if isinstance(m.get('price_1m_blended_num'), (int, float))
            and m['price_1m_blended_num'] > 0
            and isinstance(m.get('intelligence_index'), (int, float))
        ]
        if not priced:
            return None
        ranked_all = sorted(priced, key=lambda m: (float(m['price_1m_blended_num']), -float(m['intelligence_index'])))
        ranked = _dedup_releases(ranked_all, limit=6)
        shown_models = list(ranked)
        lines.append('## 💸 En düşük maliyetli güçlü yapay zekâ modelleri (Artificial Analysis)')
        lines.append('')
        lines.append('*Aktif modeller 1 milyon karma token (3:1 giriş/çıkış) API fiyatına göre sıralanır. Abonelik ücretleri ayrıdır.*')
        lines.append('')
        lines.append('| Model | 1M Token Karma Fiyat (3:1) | Zekâ Endeksi | Çıktı Hızı | İlk Yanıt | Bağlam |')
        lines.append('| --- | ---: | ---: | ---: | ---: | ---: |')
        for m in ranked:
            lines.append(
                f"| **{m['model']}** | **{_fmt_price(m)}** | {m['intelligence_index']} | {_fmt_speed(m)} | {_fmt_latency(m)} | {m.get('context_window') or '—'} |"
            )
        lines.append('')
        lines.append(
            f"**Özet:** En düşük API maliyetiyle öne çıkan aday **{ranked[0]['model']}** ({_fmt_price(ranked[0])}, Zekâ Endeksi {ranked[0]['intelligence_index']}). "
            "Çok düşük maliyetli modeller yüksek hacimli sınıflandırma ve özetleme için uygundur; zor kodlama veya derin analizde daha yüksek zekâ puanlı modellerle fiyat/performans dengesi gözetilmelidir."
        )
        lines.append('')
        lines.append(f"Veri çekilme: {retrieved or 'güncel'} (Artificial Analysis).")

    elif kind in ('followup_benchmarks', 'followup_speed', 'followup_price', 'followup_value', 'followup_limits'):
        pool = _context_models()
        shown_models = list(pool)
        if not pool and kind == 'followup_limits' and opts:
            # Allow standalone subscription-limit queries (e.g. "gemini mi claude mu kullanım limiti daha iyi")
            # to resolve representative models per requested family cleanly.
            for fam in opts:
                fam_rows = [m for m in active_models if _matches_family(m, fam)]
                fam_rows.sort(key=lambda m: float(m.get('intelligence_index') or -1.0), reverse=True)
                for m in _dedup_releases(fam_rows, limit=2):
                    if m not in pool:
                        pool.append(m)
            shown_models = list(pool)
        if not pool:
            outcome = 'partial'
            lines.append('Az önce konuştuğumuz seçenekler için bu ölçüm güncel veri setinde bulunamadı.')
        elif kind == 'followup_limits':
            fams_list = list((context or {}).get('families') or opts or ())
            fams_lbl = ' ve '.join(fams_list or ('Seçili modeller',))
            lines.append(f'## 📏 {fams_lbl} — Abonelik kullanım limitleri, kodlama ajanı kotaları ve teknik sınırlar')
            lines.append('')
            lines.append(
                '“Kullanım limiti” sorusu **bireysel abonelik / kodlama ajanı kotası** (5 saatlik yenilenen pencere, haftalık sınır, paylaşımlı havuz, dinamik tüketim), '
                '**API hız sınırı (RPM/TPM)** ve **bağlam penceresi / API fiyatı** olarak kesin biçimde ayrılmalıdır. '
                'Bağlam penceresi veya API fiyatı tek başına abonelik kullanım kotasının yerine geçmez.'
            )
            lines.append('')
            has_verified_sub = False
            if isinstance(subscription_limits, dict) and subscription_limits:
                from .subscription_limits import format_subscription_limit_section
                sub_lines, sub_sources, has_verified_sub = format_subscription_limit_section(
                    fams_list or list(subscription_limits.keys()),
                    subscription_limits,
                )
                lines.extend(sub_lines)
                lines.append('')
                if sub_sources:
                    sources = sub_sources + sources
            outcome = 'verified' if (has_verified_sub and len(fams_list) <= sum(1 for v in (subscription_limits or {}).values() if v.get('verified'))) else 'partial'
            lines.append('### 3. Teknik bağlam penceresi ve API maliyeti (abonelik kotasından ayrıdır)')
            lines.append('')
            lines.append('| Model | Bağlam Penceresi | 1M Token API Fiyatı (3:1) | Çıktı Hızı |')
            lines.append('| --- | ---: | ---: | ---: |')
            for m in pool:
                lines.append(
                    f"| **{m['model']}** | **{m.get('context_window') or '—'}** | {_fmt_price(m)} | {_fmt_speed(m)} |"
                )
            lines.append('')
            if not has_verified_sub:
                lines.append(
                    '**Abonelik sınırı notu:** Bireysel kodlama aboneliklerindeki 5 saatlik/haftalık mesaj kotaları dinamik ve plana göre değişken olduğundan bu tablo tek başına abonelik mesaj kotasını göstermez. '
                    'Hangi belirli abonelik katmanını (ör. Pro, Max/Ultra) karşılaştırmak istediğini belirtirsen ayrıca inceleyebilirim.'
                )
                lines.append('')
            lines.append(
                f"Veri erişimi: {retrieved or 'güncel'} "
                + ("(Resmî sağlayıcı abonelik belgeleri + Artificial Analysis teknik tablosu)." if has_verified_sub else "(Artificial Analysis — abonelik mesaj kotaları bu tabloda yer almaz).")
            )
        elif kind == 'followup_benchmarks':
            lines.append('## 📊 Az önce konuşulan modellerin ayrıntılı benchmark sonuçları')
            lines.append('')
            lines.append('| Model | Zekâ Endeksi | FrontierCode 2.0 | Terminal-Bench 4.0 | Çıktı Hızı | İlk Yanıt (Düşünme Dâhil) | 1M Token Karma Fiyat (3:1) | Bağlam |')
            lines.append('| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |')
            for m in pool:
                intel = str(m['intelligence_index']) if isinstance(m.get('intelligence_index'), (int, float)) else '—'
                lines.append(
                    f"| **{m['model']}** | **{intel}** | {_fmt_pct(m.get('frontiercode_2'))} | {_fmt_pct(m.get('terminalbench_4'))} | {_fmt_speed(m)} | {_fmt_latency(m)} | {_fmt_price(m)} | {m.get('context_window') or '—'} |"
                )
            lines.append('')
            lines.append(
                f"Not: Düşünme (reasoning) modellerinde “İlk Yanıt (Düşünme Dâhil)” süresi iç akıl yürütme süresini de kapsar; çıktı hızı (tok/sn) görünür yanıt akış hızıdır. Veri çekilme: {retrieved or 'güncel'} (Artificial Analysis). Eksik hücreler (—) bu model için ilgili ölçümün kamuya açık tabloda yer almadığını gösterir."
            )
        elif kind == 'followup_speed':
            ranked = sorted(
                pool,
                key=lambda m: (
                    isinstance(m.get('output_tokens_per_s'), (int, float)) and m['output_tokens_per_s'] > 0,
                    float(m.get('output_tokens_per_s') or -1.0),
                ),
                reverse=True,
            )
            shown_models = list(ranked)
            lines.append('## ⚡ Az önce konuşulan modellerin hız ve gecikme karşılaştırması')
            lines.append('')
            lines.append('*Sıralama ölçütü: Medyan çıktı hızı (tok/sn, azalan). Düşünme (reasoning) modellerinde “İlk Yanıt (Düşünme Dâhil)” süresi iç akıl yürütme süresini içerir.*')
            lines.append('')
            lines.append('| Model | Çıktı Hızı | İlk Yanıt (Düşünme Dâhil) | Zekâ Endeksi | 1M Token Karma Fiyat (3:1) |')
            lines.append('| --- | ---: | ---: | ---: | ---: |')
            for m in ranked:
                intel = str(m['intelligence_index']) if isinstance(m.get('intelligence_index'), (int, float)) else '—'
                lines.append(f"| **{m['model']}** | **{_fmt_speed(m)}** | {_fmt_latency(m)} | {intel} | {_fmt_price(m)} |")
            with_spd = [m for m in ranked if isinstance(m.get('output_tokens_per_s'), (int, float)) and m['output_tokens_per_s'] > 0]
            lines.append('')
            if len(with_spd) >= 2:
                lines.append(
                    f"**Özet:** Az önce konuşulan aynı model grubunda çıktı hızında **{with_spd[0]['model']}** ({with_spd[0]['output_tokens_per_s']:.1f} tok/sn) en hızlısı; "
                    f"**{with_spd[-1]['model']}** ({with_spd[-1]['output_tokens_per_s']:.1f} tok/sn) en yavaşı."
                )
            elif len(with_spd) == 1:
                lines.append(f"**Özet:** Bu listede hız ölçümü mevcut olan model **{with_spd[0]['model']}** ({with_spd[0]['output_tokens_per_s']:.1f} tok/sn).")
            else:
                lines.append('Bu modellerin kamuya açık hız (tok/sn) ölçümleri anlık görüntüde bulunamadı.')
            lines.append('')
            lines.append(f"Veri çekilme: {retrieved or 'güncel'} (Artificial Analysis).")
        elif kind == 'followup_price':
            ranked = sorted(
                pool,
                key=lambda m: (
                    not (isinstance(m.get('price_1m_blended_num'), (int, float)) and m['price_1m_blended_num'] > 0),
                    float(m.get('price_1m_blended_num') if isinstance(m.get('price_1m_blended_num'), (int, float)) else 1e9),
                ),
            )
            shown_models = list(ranked)
            lines.append('## 💰 Az önce konuşulan modellerin API fiyatları (1M token)')
            lines.append('')
            lines.append('*Sıralama ölçütü: 1M karma token API fiyatı (3:1 giriş/çıkış, en ucuzdan pahalıya).*')
            lines.append('')
            lines.append('| Model | 1M Token Karma Fiyat (3:1) | Zekâ Endeksi | FrontierCode 2.0 | Çıktı Hızı |')
            lines.append('| --- | ---: | ---: | ---: | ---: |')
            for m in ranked:
                intel = str(m['intelligence_index']) if isinstance(m.get('intelligence_index'), (int, float)) else '—'
                lines.append(
                    f"| **{m['model']}** | **{_fmt_price(m)}** | {intel} | {_fmt_pct(m.get('frontiercode_2'))} | {_fmt_speed(m)} |"
                )
            priced = [m for m in ranked if isinstance(m.get('price_1m_blended_num'), (int, float)) and m['price_1m_blended_num'] > 0]
            lines.append('')
            if len(priced) >= 2:
                lines.append(
                    f"**Özet:** Az önce konuşulan aynı model grubunda API maliyeti en düşük olan **{priced[0]['model']}** ({_fmt_price(priced[0])}), "
                    f"en yüksek maliyetli olan ise **{priced[-1]['model']}** ({_fmt_price(priced[-1])}). Bu ücretler API 1M token fiyatıdır; ChatGPT/Claude/Gemini bireysel abonelik planları ve kullanım limitleri ayrıdır."
                )
            elif len(priced) == 1:
                lines.append(f"**Özet:** Fiyatı kayıtlı model **{priced[0]['model']}** ({_fmt_price(priced[0])}).")
            else:
                lines.append('Bu modeller için 1M token API fiyat kaydı anlık görüntüde bulunamadı.')
            lines.append('')
            lines.append(f"Veri çekilme: {retrieved or 'güncel'} (Artificial Analysis).")
        else:  # followup_value
            scored = [
                m for m in pool
                if isinstance(m.get('intelligence_index'), (int, float))
                and isinstance(m.get('price_1m_blended_num'), (int, float))
                and m['price_1m_blended_num'] > 0
            ]
            ranked = sorted(scored, key=lambda m: (m['price_1m_blended_num'], -m['intelligence_index']))
            frontier = _cost_quality_frontier(scored, 'price_1m_blended_num')
            shown_models = list(ranked)
            lines.append('## ⚖️ Az önce konuşulan modellerde fiyat / performans')
            lines.append('')
            lines.append('| Model | Zekâ Endeksi | FrontierCode 2.0 | 1M Token Karma Fiyat (3:1) | Çıktı Hızı |')
            lines.append('| --- | ---: | ---: | ---: | ---: |')
            for m in ranked:
                intel = str(m['intelligence_index']) if isinstance(m.get('intelligence_index'), (int, float)) else '—'
                lines.append(
                    f"| **{m['model']}** | **{intel}** | {_fmt_pct(m.get('frontiercode_2'))} | {_fmt_price(m)} | {_fmt_speed(m)} |"
                )
            lines.append('')
            if len(scored) >= 2:
                lines.append('**Fiyat ve puan dengesi:** ' + ', '.join(f"**{m['model']}**" for m in frontier)
                             + '. Bu adayların her biri kendi ölçülen API fiyatında erişilebilen puanı gösterir.')
            else:
                outcome = 'partial'
                lines.append('Bu model grubunda karşılaştırma için yeterli ortak fiyat ve puan bilgisi yok.')
            lines.append('')
            lines.append(f"Veri çekilme: {retrieved or 'güncel'} (Artificial Analysis).")

    elif kind == 'smartest':
        ranked_all = sorted(
            [m for m in active_models if isinstance(m.get('intelligence_index'), (int, float))],
            key=lambda m: -float(m['intelligence_index']),
        )
        ranked = _dedup_releases(ranked_all, limit=6)
        if not ranked:
            return None
        shown_models = list(ranked)
        lines.append('## 🧠 En zeki yapay zekâ modelleri (Artificial Analysis Zekâ Endeksi)')
        lines.append('')
        lines.append('*Sıralama ölçütü: Artificial Analysis Zekâ Endeksi (en yüksekten düşüğe; her model ailesinin en yüksek puanlı sürümü).*')
        lines.append('')
        lines.append('| Model | Zekâ Endeksi | Çıktı Hızı | İlk Yanıt (Düşünme Dâhil) | 1M Token Karma Fiyat (3:1) | Bağlam |')
        lines.append('| --- | ---: | ---: | ---: | ---: | ---: |')
        for m in ranked:
            lines.append(
                f"| **{m['model']}** | **{m['intelligence_index']}** | {_fmt_speed(m)} | {_fmt_latency(m)} | {_fmt_price(m)} | {m.get('context_window') or '—'} |"
            )
        if ranked:
            top = ranked[0]
            second = ranked[1] if len(ranked) > 1 else None
            lines.append('')
            lines.append(
                f"**Değerlendirme ve öneri:** Genel akıl yürütme ve karmaşık görevlerde **{top['model']}** ({top['intelligence_index']} puan) ilk sırada yer alıyor"
                + (f". **{second['model']}** ({second['intelligence_index']} puan) ikinci sırada. " if second else ". ")
                + "En yüksek doğruluk gereken zor analizlerde bu üst düzey modellerden birini, günlük hızlı görevlerde ise maliyeti ve hızı daha dengeli bir alt modeli seçmek daha verimli olur."
            )
        lines.append('')
        lines.append(f"Veri çekilme: {retrieved or 'güncel'} (Artificial Analysis kamuya açık sıralaması; ölçüm tarihleri model bazlı ayrıca yayımlanmaz).")

    elif kind == 'fastest':
        with_speed_all = sorted(
            [m for m in active_models if isinstance(m.get('output_tokens_per_s'), (int, float)) and m['output_tokens_per_s'] > 0],
            key=lambda m: -float(m['output_tokens_per_s']),
        )
        with_speed = _dedup_releases(with_speed_all, limit=6)
        if not with_speed:
            return None
        shown_models = list(with_speed)
        lines.append('## ⚡ En hızlı yapay zekâ modelleri (Artificial Analysis)')
        lines.append('')
        lines.append('*Sıralama ölçütü: Medyan çıktı hızı (tok/sn, en yüksekten düşüğe).*')
        lines.append('')
        lines.append('| Model | Çıktı Hızı | İlk Yanıt (Düşünme Dâhil) | Zekâ Endeksi | 1M Token Karma Fiyat (3:1) |')
        lines.append('| --- | ---: | ---: | ---: | ---: |')
        for m in with_speed:
            intel = str(m['intelligence_index']) if m.get('intelligence_index') is not None else '—'
            lines.append(f"| **{m['model']}** | **{m['output_tokens_per_s']:.1f} tok/sn** | {_fmt_latency(m)} | {intel} | {_fmt_price(m)} |")
        lines.append('')
        lines.append(
            f"**Değerlendirme ve öneri:** Ham çıktı hızında **{with_speed[0]['model']}** ({with_speed[0]['output_tokens_per_s']:.1f} tok/sn) lider konumda. "
            "Çok hızlı modeller gerçek zamanlı sohbet, otomatik tamamlama ve yüksek hacimli metin işleme için idealdir; ancak derin muhakeme veya karmaşık kodlama için zekâ puanı yüksek bir modelle birlikte değerlendirmek gerekir."
        )
        lines.append('')
        lines.append(f"Veri çekilme: {retrieved or 'güncel'} (Artificial Analysis).")

    elif kind == 'value':
        priced = [
            m for m in active_models
            if isinstance(m.get('intelligence_index'), (int, float))
            and isinstance(m.get('price_1m_blended_num'), (int, float))
            and m['price_1m_blended_num'] >= 0
        ]
        if priced:
            ranked_all = _cost_quality_frontier(priced, 'price_1m_blended_num')
            ranked = _dedup_releases(ranked_all, limit=6)
            shown_models = list(ranked)
            lines.append('## 💰 Fiyat / performans olarak öne çıkan modeller')
            lines.append('')
            lines.append('*Özel sezgisel verimlilik sıralaması. Aynı veya daha yüksek puanı daha düşük API fiyatıyla veren bir seçenek varsa pahalı seçenek elenir. Bireysel abonelik planları ve kotaları ayrıdır.*')
            lines.append('')
            lines.append('| Model | Zekâ Endeksi | 1M Token Karma Fiyat (3:1) | Çıktı Hızı | Bağlam |')
            lines.append('| --- | ---: | ---: | ---: | ---: |')
            for m in ranked:
                lines.append(
                    f"| **{m['model']}** | **{m['intelligence_index']}** | {_fmt_price(m)} | {_fmt_speed(m)} | {m.get('context_window') or '—'} |"
                )
        else:
            task_priced = []
            for m in active_models:
                raw_c = str(m.get('cost_per_task_usd') or '').replace('$', '').replace(',', '').strip()
                try:
                    cval = float(raw_c)
                except ValueError:
                    continue
                if isinstance(m.get('intelligence_index'), (int, float)) and cval > 0:
                    task_priced.append(dict(m, measured_task_cost=cval))
            if not task_priced:
                return None
            ranked = _dedup_releases(_cost_quality_frontier(task_priced, 'measured_task_cost'), limit=6)
            lines.append('## 💰 Fiyat / performans olarak öne çıkan modeller')
            lines.append('')
            lines.append('*Kıyaslama görev maliyeti ile Zekâ Endeksi birlikte gösterilir. Daha düşük görev maliyetinde aynı veya daha yüksek puan alan bir seçenek varsa pahalı seçenek elenir.*')
            lines.append('')
            lines.append('| Model | Zekâ Endeksi | Görev Maliyeti | Süre / Görev | Bağlam |')
            lines.append('| --- | ---: | ---: | ---: | ---: |')
            for m in ranked:
                task_dur = f"{m['time_per_task_min']} dk/görev" if m.get('time_per_task_min') else '—'
                lines.append(
                    f"| **{m['model']}** | **{m['intelligence_index']}** | {_fmt_task_cost(m)} | {task_dur} | {m.get('context_window') or '—'} |"
                )
        lines.append('')
        cost = _fmt_price if priced else _fmt_task_cost
        lines.append(
            "**Öne çıkan adaylar:** " + " · ".join(
                f"**{m['model']}** ({m['intelligence_index']} zekâ, {cost(m)})"
                for m in ranked[:2]
            ) + (". Karma token fiyatı 3:1 giriş/çıkış varsayımıyla hesaplanır."
                 if priced else ". Görev maliyeti kıyaslamada ölçülmüştür.")
        )
        lines.append('')
        lines.append(f"Veri çekilme: {retrieved or 'güncel'} (Artificial Analysis).")

    elif kind == 'best_coding':
        # Strictly use CURRENT coding benchmarks (FrontierCode 2.0 & Terminal-Bench 4.0, or official Coding Index).
        # NEVER fall back to retired/legacy benchmarks (Terminal-Bench Hard / LiveCodeBench) as current leaders,
        # and NEVER use falsy-zero `or` fallbacks that could rank a 0% model above positive scores!
        modern_coding = [
            m for m in active_models
            if isinstance(m.get('frontiercode_2'), (int, float)) or isinstance(m.get('terminalbench_4'), (int, float))
        ]
        api_coding = [
            m for m in active_models
            if isinstance(m.get('coding_index'), (int, float))
        ]
        lines.append('## 💻 Kodlamada en iyi yapay zekâ modelleri ve kodlama ajanları')
        lines.append('')
        top_fc = top_tb = None
        if modern_coding:
            # Rank strictly by official FrontierCode 2.0 score descending (no invented composite score).
            # Terminal-Bench 4.0 is displayed in a separate column and used only as a tie-breaker or secondary sort when FC2 is absent.
            def _coding_rank(m):
                fc = m.get('frontiercode_2')
                tb = m.get('terminalbench_4')
                intel = m.get('intelligence_index')
                has_fc = isinstance(fc, (int, float))
                tb_num = float(tb) if isinstance(tb, (int, float)) else -1.0
                intel_num = float(intel) if isinstance(intel, (int, float)) else -1.0
                if has_fc:
                    return (1, float(fc), tb_num, intel_num)
                return (0, tb_num, -1.0, intel_num)

            ranked_all = sorted(modern_coding, key=_coding_rank, reverse=True)
            chosen = _dedup_releases(ranked_all, limit=6)
            shown_models = list(chosen)
            coding_focus_out = True
            lines.append('### 1. Tekil dil modelleri (Model performansı · Artificial Analysis)')
            lines.append('')
            lines.append('*Sıralama ölçütü: Artificial Analysis **FrontierCode 2.0** puanına göre (azalan). **Terminal-Bench 4.0** ayrı sütunda gösterilir; ilk sıradaki model her iki kıyaslamada birden lider olmak zorunda değildir.*')
            lines.append('')
            lines.append('| Model | FrontierCode 2.0 | Terminal-Bench 4.0 | Genel Zekâ | 1M Token Karma Fiyat (3:1) |')
            lines.append('| --- | ---: | ---: | ---: | ---: |')
            for m in chosen:
                intel = str(m['intelligence_index']) if isinstance(m.get('intelligence_index'), (int, float)) else '—'
                lines.append(
                    f"| **{m['model']}** | **{_fmt_pct(m.get('frontiercode_2'))}** | **{_fmt_pct(m.get('terminalbench_4'))}** | {intel} | {_fmt_price(m)} |"
                )
            lines.append('')
            chosen_names = {m['model'] for m in chosen}
            fc_pool = [m for m in chosen if isinstance(m.get('frontiercode_2'), (int, float))]
            tb_pool_shown = [m for m in chosen if isinstance(m.get('terminalbench_4'), (int, float))]
            tb_pool_global = [m for m in modern_coding if isinstance(m.get('terminalbench_4'), (int, float))]
            top_fc = max(fc_pool, key=lambda x: float(x['frontiercode_2'])) if fc_pool else None
            top_tb = max(tb_pool_shown, key=lambda x: float(x['terminalbench_4'])) if tb_pool_shown else None
            top_tb_global = max(tb_pool_global, key=lambda x: float(x['terminalbench_4'])) if tb_pool_global else None
            if top_tb_global and top_tb_global['model'] not in chosen_names and top_tb and float(top_tb_global['terminalbench_4']) > float(top_tb['terminalbench_4']):
                lines.append(
                    f"*Küresel not:* Yukarıdaki tablo FrontierCode 2.0’a göre ilk 6 modeli gösterir; tablo dışındaki tüm modeller arasında (küresel) en yüksek Terminal-Bench 4.0 puanı **{top_tb_global['model']}** ({_fmt_pct(top_tb_global.get('terminalbench_4'))}) modelindedir."
                )
                lines.append('')
        elif api_coding:
            ranked_all = sorted(
                api_coding,
                key=lambda m: (
                    float(m['coding_index']),
                    float(m['intelligence_index']) if isinstance(m.get('intelligence_index'), (int, float)) else -1.0,
                ),
                reverse=True,
            )
            chosen = _dedup_releases(ranked_all, limit=6)
            lines.append('### 1. Tekil dil modelleri (Artificial Analysis Coding Index)')
            lines.append('')
            lines.append('| Model | Coding Index | Genel Zekâ | Çıktı Hızı | 1M Token Karma Fiyat (3:1) |')
            lines.append('| --- | ---: | ---: | ---: | ---: |')
            for m in chosen:
                intel = str(m['intelligence_index']) if isinstance(m.get('intelligence_index'), (int, float)) else '—'
                lines.append(
                    f"| **{m['model']}** | **{m['coding_index']}** | {intel} | {_fmt_speed(m)} | {_fmt_price(m)} |"
                )
            lines.append('')
            top_fc = top_tb = chosen[0] if chosen else None
        else:
            lines.append('### 1. Tekil dil modelleri (Artificial Analysis)')
            lines.append('')
            lines.append(
                'Güncel tekil model kodlama kıyaslama verileri (FrontierCode 2.0 / Terminal-Bench 4.0) bu anlık görüntüde bulunamadı; '
                'yanıltıcı olmamak için eski nesil kıyaslama tabloları güncel liderlik sıralaması olarak gösterilmedi.'
            )
            lines.append('')

        if agents:
            lines.append('### 2. Kodlama ajanları (Ajan + model birlikte · Terminal-Bench 2.0)')
            lines.append('')
            lines.append('| Kodlama Ajanı | Arka Plan Modeli | Çözüm Oranı | Ölçüm Tarihi |')
            lines.append('| --- | --- | ---: | --- |')
            for a in agents[:5]:
                eff = f" ({a['reasoning_effort']})" if a.get('reasoning_effort') else ''
                lines.append(f"| **{a['agent']}** | {a['model']}{eff} | **{a['display_accuracy']}** | {a.get('date') or '—'} |")
            lines.append('')

        if top_fc or top_tb:
            if not modern_coding:
                rec = f"Artificial Analysis Coding Index ölçümlerinde **{top_fc['model']}** ({top_fc['coding_index']} puan) ilk sırada yer alıyor."
            elif not top_fc or not top_tb:
                top, metric, key = (top_fc, 'FrontierCode 2.0', 'frontiercode_2') if top_fc else (top_tb, 'Terminal-Bench 4.0', 'terminalbench_4')
                rec = f"{metric} ölçümlerinde **{top['model']}** ({_fmt_pct(top[key])}) ilk sırada yer alıyor."
            elif top_fc['model'] == top_tb['model']:
                rec = (
                    f"Güncel ölçümlerde tekil model olarak **{top_fc['model']}** "
                    f"(FrontierCode 2.0 {_fmt_pct(top_fc.get('frontiercode_2'))}, Terminal-Bench 4.0 {_fmt_pct(top_fc.get('terminalbench_4'))}) "
                    "hem yazılım mühendisliği hem terminal tabanlı kodlama görevlerinde en üst sırada yer alıyor."
                )
            else:
                rec = (
                    f"Güncel tekil model ölçümlerinde yazılım/kodlama görevlerinde (FrontierCode 2.0) **{top_fc['model']}** ({_fmt_pct(top_fc.get('frontiercode_2'))}), "
                    f"terminal ve araç kullanım ağırlıklı görevlerde (Terminal-Bench 4.0) ise **{top_tb['model']}** ({_fmt_pct(top_tb.get('terminalbench_4'))}) öne çıkıyor."
                )
            lines.append(
                f"**Değerlendirme ve öneri:** {rec} "
                "Tekil model puanı ile ajan içindeki gerçek kullanım başarımı ayrı ölçülür; büyük depolarda otonom düzenleme için ajan sıralamasını (Terminal-Bench 2.0), "
                "API maliyeti önceliğin varsa 1M token karma fiyatı daha düşük güçlü modelleri tercih etmen daha verimli olur."
            )
            lines.append('')
        lines.append(
            f"Veri çekilme: {retrieved or 'güncel'} (Artificial Analysis canlı liderlik tablosu — model bazlı ölçüm tarihi ayrıca yayımlanmaz; "
            "Terminal-Bench 2.0 ajan ölçüm tarihleri tabloda belirtilmiştir)."
        )

    elif kind == 'coding_models_compare':
        coding_focus = bool(intent.get('coding_focus', False))
        suffix = 'kodlama karşılaştırması' if coding_focus else 'karşılaştırması'
        lines.append(f"## 💻 {' ve '.join(opts)} {suffix}")
        lines.append('')
        families = {fam: [m for m in active_models if _matches_family(m, fam)] for fam in opts}
        if not any(families.values()):
            return None

        coding_metrics = (
            ('frontiercode_2', 'FrontierCode 2.0', _fmt_pct),
            ('terminalbench_4', 'Terminal-Bench 4.0', _fmt_pct),
            ('coding_index', 'Coding Index', str),
        )
        metrics = [metric for metric in coding_metrics if any(
            isinstance(m.get(metric[0]), (int, float)) for models in families.values() for m in models
        )]
        shared = [
            metric for metric in metrics
            if all(any(isinstance(m.get(metric[0]), (int, float)) for m in models)
                   for models in families.values())
        ]
        # Select representatives using the same benchmark when possible.
        # Incomparable scores never form a weighted cross-benchmark number.
        priorities = [metric[0] for metric in shared or metrics]
        ranking = (priorities + ['intelligence_index']) if coding_focus else ['intelligence_index'] + priorities

        def compared_rank(model):
            return tuple(float(model[key]) if isinstance(model.get(key), (int, float))
                         else -1.0 for key in ranking)

        columns = ['Model', 'Genel Zekâ'] + [label for _, label, _ in metrics] + [
            'Çıktı Hızı', 'İlk Yanıt', '1M Token API Fiyatı (3:1)',
        ]
        lines.append('| ' + ' | '.join(columns) + ' |')
        lines.append('| ' + ' | '.join(['---'] + ['---:'] * (len(columns)-1)) + ' |')
        for fam, models in families.items():
            named = set((context or {}).get('models') or ()) if intent.get('followup') else set()
            frozen = [m for m in models if m['model'] in named]
            ranked = frozen or _dedup_releases(sorted(models, key=compared_rank, reverse=True), limit=2)
            shown_models.extend(ranked)
            if not ranked:
                lines.append('| ' + ' | '.join([f'**{fam}** · Kayıt yok'] + ['—'] * (len(columns)-1)) + ' |')
            for m in ranked:
                intel = m.get('intelligence_index')
                row = [f"**{m['model']}**", str(intel) if isinstance(intel, (int, float)) else '—']
                row.extend(fmt(m[key]) if isinstance(m.get(key), (int, float)) else '—'
                           for key, _, fmt in metrics)
                lines.append('| ' + ' | '.join(row + [_fmt_speed(m), _fmt_latency(m), _fmt_price(m)]) + ' |')

        lines.append('')
        shared_shown = [metric for metric in shared if all(
            any(_matches_family(m,fam) and isinstance(m.get(metric[0]),(int,float)) for m in shown_models)
            for fam in opts)]
        for key, label, fmt in shared_shown:
            best = [m for m in shown_models if isinstance(m.get(key), (int, float))]
            top_score = max(m[key] for m in best)
            leaders = [f"**{m['model']}** ({fmt(m[key])})" for m in best if m[key] == top_score]
            note = 'aynı puanda' if len(leaders) > 1 else 'öne çıkıyor'
            lines.append(f"- **{label}:** {' ve '.join(leaders)} {note}. Bu sonuç yalnızca aynı ölçümde değerlendirilen sürümler için geçerli.")
        if coding_focus and not shared_shown:
            outcome = 'partial'
            lines.append('Bütün aileleri kapsayan ortak bir kodlama ölçümü yok. Mevcut puanlarla bir kodlama lideri belirlenemiyor.')
        elif any(not models for models in families.values()):
            outcome = 'partial'
            lines.append('Ailelerden en az biri bu veri setinde yok. Model seçimi için karşılaştırma eksik.')
        if not coding_focus and all(any(m.get('intelligence_index') is not None and _matches_family(m, fam)
                                        for m in shown_models) for fam in opts):
            leader = max((m for m in shown_models if m.get('intelligence_index') is not None),
                         key=lambda m: m['intelligence_index'])
            lines.append(f"Gösterilen sürümler arasında Genel Zekâ Endeksi’nde **{leader['model']}** "
                         f"**{leader['intelligence_index']}** puana sahip. Kullanım amacına göre kodlama, hız ve maliyeti ayrı değerlendirebilirsin.")

        def _matches_agent_family(a, fam):
            f = fold(fam)
            hay = fold(f"{a.get('agent', '')} {a.get('model', '')}")
            return bool(re.search(r'(?<!\w)' + re.escape(f) + r'(?!\w)', hay))

        agent_groups = {fam: [a for a in agents if _matches_agent_family(a, fam)][:2] for fam in opts}
        if coding_focus and any(agent_groups.values()):
            lines.append('')
            lines.append('**Terminal-Bench 2.0 (ajan ve model birlikte)**')
            for fam, entries in agent_groups.items():
                if not entries:
                    lines.append(f'- **{fam}:** Bu ajan veri setinde eşleşen kayıt yok.')
                for a in entries:
                    lines.append(f"- **{a['agent']} + {a['model']}** · {a['display_accuracy']} (ölçüm: {a.get('date') or 'belirtilmemiş'})")
        elif len(sources) > 1:
            sources.pop()
        lines.append('')
        lines.append('Çıktı hızı yanıtın üretilme hızıdır. İlk yanıt gecikmesi, toplam görev süresi ve abonelik ücretleri ayrı ölçütlerdir.')
        lines.append(f"Veri çekilme: {retrieved or 'belirtilmemiş'} (Artificial Analysis).")

    elif kind == 'coding_agents_compare':
        if not agents:
            return None
        lines.append(f"## 🤖 {' ve '.join(opts)} — Kodlama ajanı karşılaştırması (Terminal-Bench 2.0)")
        lines.append('')
        lines.append('Kodlama ajanlarının başarımı yalnızca arka plandaki dil modeline değil; terminal yürütme, dosya düzenleme ve bağlam yönetimi mimarisine birlikte bağlıdır. *Sıralama ölçütü: Terminal-Bench 2.0 çözüm oranı (azalan).*')
        lines.append('')
        lines.append('| Kodlama Ajanı | Arka Plan Modeli | Çözüm Oranı (Terminal-Bench 2.0) | Ölçüm Tarihi |')
        lines.append('| --- | --- | ---: | --- |')
        matched_rows = []
        missing = []
        for opt in opts:
            o_fold = fold(opt)
            sub = sorted(
                [a for a in agents if o_fold in fold(a['agent'])],
                key=lambda a: -float(a.get('accuracy') or 0.0),
            )
            if not sub:
                missing.append(opt)
            else:
                matched_rows.extend(sub[:3])
        if not matched_rows:
            return None
        # Strictly obey the declared descending solution-rate sort order across all compared agents!
        matched_rows.sort(key=lambda a: -float(a.get('accuracy') or 0.0))
        for a in matched_rows:
            eff = f" ({a['reasoning_effort']})" if a.get('reasoning_effort') else ''
            lines.append(f"| **{a['agent']}** | {a['model']}{eff} | **{a['display_accuracy']}** | {a.get('date') or '—'} |")
        for miss in missing:
            lines.append(f"| **{miss}** · Kayıt yok | — | — | — |")
        lines.append('')
        if missing:
            outcome = 'partial'
            lines.append('Bir veya daha fazla ajan için kayıt eksik. Bu tabloyla ortak bir lider belirlenemiyor.')
        else:
            lines.append('Çözüm oranları tabloda belirtilen ajan ve model çiftleri için geçerli.')
        lines.append('')
        stamp = str(snapshot.get('coding_agents_retrieved') or '')[:16].replace('T', ' ')
        lines.append(f"Veri erişimi: {stamp or 'belirtilmemiş'} (Terminal-Bench 2.0 & Artificial Analysis).")

    else:
        return None

    previous_names = list((context or {}).get('models') or ()) if kind.startswith('followup_') else []
    previous_families = list((context or {}).get('families') or ()) if kind.startswith('followup_') else []
    shown_names = [m['model'] for m in shown_models]
    if previous_names and (absent := [name for name in previous_names if name not in shown_names]):
        outcome = 'partial'
        if shown_names:
            lines.append('Bu veri setinde eksik kalan sürümler: ' + ', '.join(absent) + '.')
    return {
        'text': '\n'.join(lines).strip(),
        'sources': sources,
        'provider': 'Artificial Analysis + Terminal-Bench 2.0' if len(sources) > 1 else 'Artificial Analysis',
        'cached': bool(snapshot.get('cached')),
        'cache_age_seconds': snapshot.get('cache_age_seconds', 0.0),
        'kind': kind,
        'outcome': outcome,
        'models_count': len(all_models),
        'agents_count': len(agents),
        'context': {
            'kind': kind,
            'entity_type': 'agent' if agent_context else 'model',
            'models': list(dict.fromkeys([*previous_names, *shown_names])),
            'families': list(dict.fromkeys([*previous_families, *(opts or _detect_families(shown_models))])),
            'coding_focus': coding_focus_out,
            'retrieved': snapshot.get('retrieved') or '',
        },
    }
