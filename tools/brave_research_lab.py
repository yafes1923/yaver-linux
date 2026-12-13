"""Independent Brave experiment; never installed as a Yaver provider.

Default is offline diagnosis. Live retrieval requires a locally recorded free
quota confirmation. No model/API/CLI is invoked: synthesis and semantic review
are separate, explicit steps. Lexical checks never assign a truth grade.
"""
import argparse
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from datetime import datetime
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import threading
import time
from urllib.parse import urlsplit
from urllib import robotparser

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'src'))
from yaver_linux.network.brave import BraveSearch, parse_results
from yaver_linux.network.budget import SearchBudget
from yaver_linux.network.errors import category
from yaver_linux.network.relevance import localization_params
from yaver_linux.network.research_policy import grounded, primary, safe_query, window, _numbers
from yaver_linux.network.web import read_page, request, safe_url

QUESTIONS = ROOT / 'tests/fixtures/brave15_questions.json'
BASELINE = ROOT / '.dev/ui-brave-2026-11-11/live.json'
GRADES = ('tam', 'kısmi', 'doğrulanamadı', 'hatalı', 'teknik başarısızlık')
MAX_CALLS = 30


def save_new(path, value):
    """Never overwrite earlier evidence; refuse symlinks and existing files."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    with path.open('x', encoding='utf-8') as stream:
        json.dump(value, stream, ensure_ascii=False, indent=2)
    path.chmod(0o600)


def diagnosis():
    baseline = json.loads(BASELINE.read_text())
    assessment = json.loads((BASELINE.parent / 'assessment.json').read_text())
    questions = json.loads(QUESTIONS.read_text())
    rows = []
    for index, (question, old, review) in enumerate(zip(questions, baseline['questions'], assessment), 1):
        if question['text'] != old['query']:
            raise ValueError('baseline_question_mismatch')
        network = old.get('network_result') or {}
        rows.append(dict(index=index, question=question['text'], old_answer=old['answer'],
                         old_grade=review['status'], old_seconds=old['elapsed'],
                         old_api_calls=old.get('brave_http_attempts', 0),
                         diagnostics=network.get('diagnostics', {}),
                         old_plan=network.get('plan', {}),
                         old_review=review, new_grade=None, new_seconds=None,
                         comparison='not_run'))
    return dict(mode='offline_diagnosis', brave_calls=0, model_calls=0,
                fixture_sha256=hashlib.sha256(QUESTIONS.read_bytes()).hexdigest(), rows=rows)


def consent_check(value, methods):
    # A successful API response or a local ledger is not billing confirmation.
    if value.get('free_credits_only') is not True or value.get('paid_overage_disabled') is not True:
        raise ValueError('free_quota_not_confirmed')
    confirmed = datetime.fromisoformat(value.get('confirmed_at', ''))
    now = datetime.now().astimezone()
    if confirmed.tzinfo is None or not 0 <= (now-confirmed).total_seconds() < 86400:
        raise ValueError('quota_confirmation_stale')
    cap = value.get('max_calls')
    if type(cap) is not int or not 1 <= cap <= MAX_CALLS:
        raise ValueError('invalid_call_cap')
    remaining = value.get('remaining_free_requests')
    if type(remaining) is not int or remaining < cap:
        raise ValueError('insufficient_confirmed_free_quota')
    if not set(methods) <= set(value.get('included_methods', [])):
        raise ValueError('method_not_confirmed_in_plan')
    return cap


class TrialSearch:
    """One request per method/question, no fallback and no automatic retry."""
    def __init__(self, cap, client=None, budget=None, clock=time.monotonic, sleep=time.sleep):
        self.cap = cap
        self.client = client or BraveSearch()
        self.budget = budget or SearchBudget(ROOT / '.runtime/search-budget.sqlite3')
        self.calls = 0
        self.clock, self.sleep = clock, sleep
        self.last = None
        self.last_trace = []

    def search(self, question, method, plan=None):
        self.last_trace = []
        if method not in ('context', 'web'):
            raise ValueError('unknown_method')
        query = safe_query(question)
        if self.calls >= self.cap:
            raise ValueError('experiment_call_cap')
        # A local keyring rejection is known to precede any HTTP request.
        # Check it before reserving; never loop over 15 questions on this error.
        if isinstance(self.client, BraveSearch):
            self.client._authorized_key(query)
        loc = localization_params(query, query)
        # "Current rate/version" is not "published in the last 24h".
        # Only explicit event windows constrain indexed publication dates.
        plan = plan or {}
        loc.pop('freshness', None)
        if plan.get('time') in ('today', '24h'):
            loc['freshness'] = 'pd'
        elif plan.get('time') == 'week':
            loc['freshness'] = 'pw'
        elif plan.get('time') == 'yesterday':
            span = window(plan)
            loc['freshness'] = span[0].date().isoformat()+'to'+span[0].date().isoformat()
        self.budget.preflight()
        if self.last is not None:
            self.sleep(max(0, 1.1-(self.clock()-self.last)))
        self.budget.reserve()
        self.calls += 1
        self.last = self.clock()
        self.client.trace = []
        try:
            if method == 'context':
                result = self.client.llm_context(query, maximum_number_of_tokens=4096, **loc)
            else:
                # Extra snippets improve selection, but remain indexed excerpts.
                data = self.client._get_json('/res/v1/web/search', dict(q=query, count=8,
                    safesearch='strict', spellcheck='false', extra_snippets='true', **loc))
                result = parse_results(data, 'web')
                extras = {row.get('url'): row.get('extra_snippets', [])
                          for row in data.get('web', {}).get('results', []) if isinstance(row, dict)}
                for hit in result['hits']:
                    chunks = extras.get(hit['url'], [])
                    hit['selection_excerpt'] = '\n'.join(x[:1200] for x in chunks[:5] if isinstance(x, str)) if isinstance(chunks, list) else ''
            return dict(result, outbound_query=query, parameters=loc)
        finally:
            self.last_trace = deepcopy(self.client.trace)


def child_read(url):
    """Real production reader in a process with a wall timeout set by its parent."""
    count = 0
    delays = {}
    def fetch(target):
        nonlocal count
        if count >= 8:
            raise ValueError('source_http_cap')
        count += 1
        result = request(target, limit=500_000, timeout=2)
        if urlsplit(target).path == '/robots.txt' and result[0] == 200:
            robots = robotparser.RobotFileParser()
            robots.parse(result[2].decode('utf-8', errors='replace').splitlines())
            delay = robots.crawl_delay('YaverLinux') or robots.crawl_delay('*') or 1
            rate = robots.request_rate('YaverLinux') or robots.request_rate('*')
            if rate:
                delay = max(delay, rate.seconds/max(1, rate.requests))
            delays[urlsplit(target).hostname] = max(1, delay)
        return result
    try:
        return dict(page=read_page(url, fetch=fetch), source_http_requests=count, host_delays=delays)
    except (ValueError, OSError):
        # Never copy untrusted remote errors/response bodies into a log.
        return dict(error='source_unavailable_or_restricted', source_http_requests=count, host_delays=delays)


def isolated_read(url):
    try:
        done = subprocess.run([sys.executable, str(Path(__file__).resolve()), 'read', '--url', safe_url(url)],
                              capture_output=True, timeout=9, check=False)
        if done.returncode or len(done.stdout) > 200_000:
            return {'error': 'source_worker_failed'}
        value = json.loads(done.stdout)
        if not isinstance(value, dict):
            raise ValueError
        return value
    except subprocess.TimeoutExpired:
        return {'error': 'source_wall_timeout', 'source_http_requests': None}
    except (ValueError, OSError):
        return {'error': 'source_worker_failed'}


class SelectiveReader:
    def __init__(self, reader=isolated_read, clock=time.monotonic, sleep=time.sleep):
        self.reader = reader
        self.cache = {}
        self.calls = 0
        self.lock = threading.Lock()
        self.host_locks = {}
        self.next_access = {}
        self.clock, self.sleep = clock, sleep

    def one(self, url):
        url = safe_url(url)
        host = urlsplit(url).hostname
        with self.lock:
            guard = self.host_locks.setdefault(host, threading.Lock())
        with guard:
            if url in self.cache:
                return dict(deepcopy(self.cache[url]), cached_read=True)
            self.sleep(max(0, self.next_access.get(host, 0)-self.clock()))
            with self.lock:
                self.calls += 1
            value = self.reader(url)
            for seen_host, delay in value.get('host_delays', {}).items():
                self.next_access[seen_host] = self.clock()+delay
            self.next_access[host] = max(self.next_access.get(host, 0), self.clock()+1)
            page = value.get('page')
            if page:
                final = safe_url(page['url'])
                page.update(untrusted=True, provenance='page_read', from_llm_context=False)
                page['sha256'] = hashlib.sha256(page['text'].encode()).hexdigest()
                self.cache[final] = deepcopy(value)
            # Failed reads are cached too: do not retry a robots/timeout failure.
            self.cache[url] = deepcopy(value)
            return dict(value, cached_read=False)

    def select(self, hits, limit=2):
        urls = []
        # Stable order: prefer first-party candidates, retain Brave order within
        # a tier. This is a lead ranking, never a reliability certificate.
        if not 1 <= limit <= 2:
            raise ValueError('source_selection_cap')
        valid = []
        for hit in hits:
            try:
                valid.append(dict(hit, url=safe_url(hit.get('url'))))
            except (ValueError, TypeError):
                continue
        for hit in sorted(valid, key=lambda h: not primary(h['url'])):
            try:
                url = safe_url(hit.get('url'))
            except ValueError:
                continue
            if url not in urls:
                urls.append(url)
            if len(urls) >= limit:
                break
        with ThreadPoolExecutor(max_workers=2) as pool:
            values = list(pool.map(self.one, urls))
        return [dict(requested_url=u, **v) for u, v in zip(urls, values)]


def check_claims(raw, pages, now=None):
    """Lexical/temporal rejection only; matching text cannot prove truth."""
    now = now or datetime.now().astimezone()
    numeric_input = deepcopy(raw)
    # Turkish clock punctuation ("saat 21.12.54") is not a different number
    # from the cited "21:12:54". Only explicit clock context is normalized;
    # version numbers and quote/source text remain untouched.
    for claim in numeric_input.get('claims', []):
        if isinstance(claim, dict) and isinstance(claim.get('text'), str):
            claim['text'] = re.sub(r'(?i)(\bsaat\s+)([0-2]?\d)[.]([0-5]\d)[.]([0-5]\d)\b',
                                   r'\1\2:\3:\4', claim['text'])
    accepted, rejected = grounded(json.dumps(numeric_input, ensure_ascii=False), pages)
    candidates = {c['id']: c for c in raw['claims'] if isinstance(c, dict) and isinstance(c.get('id'), str)}
    out = []
    for claim in accepted:
        original = candidates[claim['id']]
        reason = ''
        stamp = original.get('event_at')
        state = original.get('event_status', 'unknown')
        if state not in ('unknown', 'planned', 'completed'):
            reason = 'event_status_invalid'
        if stamp:
            try:
                event = datetime.fromisoformat(stamp.replace('Z', '+00:00'))
                if event.tzinfo is None:
                    raise ValueError
                if event > now and state != 'planned':
                    reason = 'future_event_not_planned'
            except (ValueError, TypeError, AttributeError):
                reason = 'event_time_invalid'
        byid = {p['id']: p for p in pages}
        for support in claim['support']:
            page = byid[support['source']]
            if original.get('published') and original['published'] != page.get('published'):
                reason = 'publication_mismatch'
        quote = ' '.join(s['quote'] for s in claim['support'])
        if stamp and not reason:
            if 'date:'+event.date().isoformat() not in _numbers(quote):
                reason = 'event_date_absent_from_quote'
        planned = re.search(r'\bwill\b|scheduled|planlan|ziyaret edecek|katılacak|gerçekleştirilecek', quote, re.I)
        completed = re.search(r'ziyaret etti|katıldı|gerçekleşti|yapıldı|\btook place\b', claim['text'], re.I)
        if planned and (state == 'completed' or completed):
            reason = 'planned_quote_as_completed'
        if reason:
            rejected[reason] = rejected.get(reason, 0)+1
        else:
            out.append(original)
    return dict(lexically_supported=out, rejected=rejected, truth_grade=None,
                requires_independent_semantic_review=True)


def lab_primary(url):
    host = (urlsplit(url).hostname or '').lower()
    return primary(url) or host.endswith(('.gov.tr', '.gov')) or host == 'gemini.google'


def lab_curate(result, plan=None, now=None):
    """Experiment: keep secondary evidence as attributed, partial evidence.

    Publication is not event time. Event-window coverage is checked in the
    draft/review and independent audit, never inferred from an access stamp.
    """
    accepted, seen = [], set()
    rejected = {}
    for original in sorted(result.get('evidence', []), key=lambda p: (p.get('from_llm_context', False), not lab_primary(p.get('url', '')))):
        try:
            url = safe_url(original.get('url'))
        except ValueError:
            rejected['unsafe_url'] = rejected.get('unsafe_url', 0)+1
            continue
        text = original.get('text', '')
        identity = hashlib.sha256(' '.join(text.split()).encode()).hexdigest() if isinstance(text, str) else ''
        if url in seen or identity in seen or not isinstance(text, str) or len(text.strip()) < 35 or original.get('snippet_only'):
            continue
        seen.update((url, identity))
        accepted.append(dict(original, url=url, id='S'+str(len(accepted)+1),
                             primary=lab_primary(url),
                             provenance='provider_extract' if original.get('from_llm_context') else 'page_read'))
        if len(accepted) == 3:
            break
    return accepted, dict(rejected=rejected, candidates=len(result.get('results', [])))


def live(output, consent_path, methods, daily_limit=50):
    cap = consent_check(json.loads(consent_path.read_text()), methods)
    rows = diagnosis()['rows']
    required = len(rows)*len(methods)
    if required > cap:
        raise ValueError('full_run_exceeds_confirmed_cap')
    # Refuse a nonempty run directory, even after interruption: uncertain calls
    # must be investigated manually rather than replayed.
    output.mkdir(mode=0o700, parents=True, exist_ok=True)
    if any(output.iterdir()):
        raise ValueError('existing_run_protected')
    search, reader = TrialSearch(cap), SelectiveReader()
    if daily_limit != 50:
        # Explicit user authorization for the experiment only. Production
        # defaults and previous reservations are never changed or reset.
        consent = json.loads(consent_path.read_text())
        if consent.get('experiment_daily_limit') != daily_limit:
            raise ValueError('daily_limit_override_not_authorized')
        search.budget.daily_limit = daily_limit
    search.budget.preflight()
    save_new(output/'session.json', dict(started=datetime.now().astimezone().isoformat(),
        methods=methods, cap=cap, model='none', phase='retrieval_only',
        questions_sha256=hashlib.sha256(QUESTIONS.read_bytes()).hexdigest(),
        note='No synthesis timing or accuracy grade; independent review pending.'))
    for row in rows:
        for method in methods:
            index = row['index']
            # This record is written BEFORE the first possible HTTP call.
            save_new(output/f'{index:02d}-{method}-started.json', dict(question=row['question'], method=method))
            started = time.monotonic()
            before, before_reads = search.calls, reader.calls
            result = dict(question=row['question'], method=method, final_answer=None,
                          grade=None, verified_claims=[], unverified_claims=[],
                          evaluation='retrieval_only_independent_review_pending')
            try:
                found = search.search(row['question'], method, row['old_plan'])
                result.update(retrieval=found, reads=reader.select(found['hits']))
            except (ValueError, OSError) as exc:
                code = category(exc)
                result.update(error_code=code,
                              grade='doğrulanamadı' if code == 'empty' else 'teknik başarısızlık')
            result.update(api_calls=len(search.last_trace), reservations=search.calls-before,
                          http_responses=sum(e.get('status') is not None for e in search.last_trace),
                          page_reads=reader.calls-before_reads,
                          elapsed=round(time.monotonic()-started, 3), http=search.last_trace)
            save_new(output/f'{index:02d}-{method}.json', result)
            if result.get('error_code') in ('auth', 'forbidden', 'quota', 'quota_daily', 'quota_monthly', 'rate_limit') or (result.get('error_code') and not search.last_trace):
                return


def cached_response(directory, index, data):
    """Production UI consumes genuine saved retrieval, never fabricated pages."""
    record = json.loads((directory/f'{index:02d}-context.json').read_text())
    if record.get('evaluation') != 'retrieval_only_independent_review_pending':
        raise ValueError('not_real_retrieval_record')
    pages = []
    for entry in record.get('reads', []):
        if entry.get('page'):
            pages.append(entry['page'])
    seen = {p['url'] for p in pages}
    hits = record.get('retrieval', {}).get('hits', [])
    for hit in hits:
        if hit['url'] not in seen and hit.get('from_llm_context'):
            pages.append(hit)
            seen.add(hit['url'])
    plan = data.get('research_plan') or {}
    accepted, stats = lab_curate(dict(evidence=pages, results=hits), plan)
    sources = [{k: p.get(k, '') for k in ('url', 'title', 'published', 'modified', 'crawled', 'retrieved', 'provenance')}
               for p in accepted]
    sources += [{k: h.get(k, '') for k in ('url', 'title', 'published', 'crawled', 'retrieved')}
                for h in hits if h['url'] not in {p['url'] for p in accepted}][:max(0, 5-len(sources))]
    return dict(text='Gerçek Brave ve kaynak okuma kayıtları önbellekten alındı.',
                evidence=accepted, sources=sources, results=hits, cached=True,
                provider='Brave LLM Context + bağımsız okuyucu (kayıtlı gerçek veri)',
                research_plan=plan, query=data['query'], kind=data.get('kind', 'web'),
                diagnostics=dict(stage='cached_evidence_ready', api_attempts=0, http=[],
                                 page_reads=0, prior_api_calls=record['api_calls'],
                                 prior_page_reads=record['page_reads'], accepted=len(accepted),
                                 rejected=stats['rejected']))


def cached_worker(directory, index_path):
    for line in sys.stdin:
        data = {}
        try:
            if len(line) > 8000:
                raise ValueError('request_size')
            data = json.loads(line)
            if data.get('op') == 'search':
                index = int(json.loads(index_path.read_text())['index'])+1
                if not 1 <= index <= 15:
                    raise ValueError('index')
                result = cached_response(directory, index, data)
            elif data.get('op') == 'market':
                from yaver_linux.network.market import crypto
                result = crypto(data['product'])
            elif data.get('op') == 'exchange':
                from yaver_linux.network.market import exchange
                result = exchange(data['pair'])
            else:
                raise ValueError('unsupported_operation')
        except (ValueError, OSError, KeyError, TypeError):
            result = {'error': 'Deney kaynağı/veri kaynağı okunamadı; yeni Brave isteği yapılmadı.'}
        result.update({k: data.get(k, '') for k in ('request_id', 'conversation_id', 'turn_id')},
                      operation=data.get('op', ''))
        print(json.dumps(result, ensure_ascii=False), flush=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('mode', nargs='?', default='diagnose', choices=('diagnose', 'live', 'read', 'preflight', 'cached-worker'))
    parser.add_argument('--output', type=Path)
    parser.add_argument('--consent', type=Path)
    parser.add_argument('--methods', nargs='+', choices=('context', 'web'), default=['context', 'web'])
    parser.add_argument('--url')
    parser.add_argument('--daily-limit', type=int, default=50)
    parser.add_argument('--evidence', type=Path)
    parser.add_argument('--question-index', type=Path)
    args = parser.parse_args()
    if args.mode == 'cached-worker':
        if not args.evidence or not args.question_index:
            parser.error('--evidence and --question-index required')
        cached_worker(args.evidence, args.question_index)
    elif args.mode == 'preflight':
        client = BraveSearch()
        try:
            client._authorized_key('Brave araştırma yetki kontrolü')
            print(json.dumps(dict(keyring_available=True, brave_calls=0)))
        except (ValueError, OSError):
            print(json.dumps(dict(keyring_available=False, brave_calls=0)))
            raise SystemExit(2)
    elif args.mode == 'read':
        print(json.dumps(child_read(safe_url(args.url)), ensure_ascii=False))
    elif args.mode == 'diagnose':
        if not args.output:
            parser.error('--output required')
        save_new(args.output, diagnosis())
    else:
        if not args.output or not args.consent or len(set(args.methods)) != len(args.methods):
            parser.error('unique methods, --consent and --output required')
        live(args.output, args.consent, args.methods, args.daily_limit)


if __name__ == '__main__':
    main()
