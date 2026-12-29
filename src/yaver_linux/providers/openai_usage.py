"""OpenAI API token usage, pricing estimates, model filtering, and persistent budget ledger.

Stores only non-secret operational metrics (timestamps, model IDs, token counts, estimated USD cost).
Never stores API keys, prompts, or responses.
"""
from datetime import datetime, timezone
import os
from pathlib import Path
import re
import sqlite3
import threading

from ..db_recovery import acknowledge, connect, open_or_recover, recovered_at

DEFAULT_TEST_BUDGET_USD = 4.84

# USD per 1,000,000 tokens: (input, cached_input, output)
# Reference OpenAI API standard tier pricing; used for transparent local cost estimation.
MODEL_PRICING_PER_1M = {
    'gpt-4.1-nano': (0.10, 0.025, 0.40),
    'gpt-4.1-mini': (0.40, 0.10, 1.60),
    'gpt-4.1': (2.00, 0.50, 8.00),
    'gpt-4o-mini': (0.15, 0.075, 0.60),
    'gpt-4o': (2.50, 1.25, 10.00),
    'gpt-5-nano': (0.05, 0.005, 0.40),
    'gpt-5-mini': (0.25, 0.025, 2.00),
    'gpt-5': (1.25, 0.125, 10.00),
    'gpt-5.1': (1.25, 0.125, 10.00),
    'gpt-5.2': (1.75, 0.175, 14.00),
    'gpt-5.4-nano': (0.20, 0.02, 1.25),
    'gpt-5.4-mini': (0.75, 0.075, 4.50),
    'gpt-5.4': (2.50, 0.25, 15.00),
    'gpt-5.5': (5.00, 0.50, 30.00),
    'gpt-5.6-luna': (0.20, 0.02, 1.20),
    'gpt-5.6-terra': (2.00, 0.20, 12.00),
    'gpt-5.6-sol': (4.00, 0.40, 20.00),
    'gpt-6-luna': (0.10, 0.005, 0.50),
    'gpt-6-sol': (2.00, 0.10, 10.00),
    'gpt-6-astra': (10.00, 1.00, 50.00),
    'gpt-6.1-terra': (1.00, 0.05, 5.00),
    'gpt-6.1-sol': (2.00, 0.10, 10.00),
    'gpt-6.2-sol': (2.00, 0.10, 10.00),
    'gpt-6.2-astra': (8.00, 0.40, 40.00),
    'o4-mini': (1.10, 0.275, 4.40),
    'o3-mini': (1.10, 0.55, 4.40),
    'o3': (2.00, 0.50, 8.00),
}

# Economical, fast, high-accuracy order for Yaver's structured Turkish research pipeline.
RECOMMENDED_RESEARCH_ORDER = (
    'gpt-6-luna',
    'gpt-5.6-luna',
    'gpt-4.1-mini',
    'gpt-5-mini',
    'gpt-5.4-mini',
    'gpt-4o-mini',
    'gpt-6.1-terra',
    'gpt-5.6-terra',
    'gpt-4.1-nano',
    'gpt-5-nano',
    'gpt-5.4-nano',
    'gpt-4.1',
    'gpt-4o',
    'gpt-5',
    'gpt-6.2-sol',
    'gpt-6.1-sol',
    'gpt-6-sol',
)

_NON_CHAT_TOKENS = (
    'whisper', 'tts', 'dall-e', 'embedding', 'moderation', 'realtime',
    'audio', 'transcribe', 'image', 'sora', 'babbage', 'davinci',
    'search-preview', 'search-api', 'diarize', 'codex', 'computer-use',
    'deep-research', 'instruct', 'ft:', 'chat-latest', 'o1-preview', 'o1-mini',
)


def lookup_pricing(model_id: str):
    """Return (input_per_1m, cached_input_per_1m, output_per_1m) or None."""
    mid = str(model_id or '').strip().lower()
    if not mid:
        return None
    if mid in MODEL_PRICING_PER_1M:
        return MODEL_PRICING_PER_1M[mid]
    for base in sorted(MODEL_PRICING_PER_1M, key=len, reverse=True):
        if mid.startswith(base + '-'):
            return MODEL_PRICING_PER_1M[base]
    return None


def estimate_cost_usd(model_id: str, input_tokens: int, output_tokens: int, cached_input_tokens: int = 0):
    """Estimate USD cost for a single API call. Returns (cost_usd, pricing_known)."""
    if str(model_id or '').endswith(':free'):
        return 0.0, True
    rates = lookup_pricing(model_id)
    if not rates:
        return 0.0, False
    in_rate, cached_rate, out_rate = rates
    in_tok = max(0, int(input_tokens or 0))
    cached_tok = min(in_tok, max(0, int(cached_input_tokens or 0)))
    uncached_tok = max(0, in_tok - cached_tok)
    out_tok = max(0, int(output_tokens or 0))
    cost = (uncached_tok * in_rate + cached_tok * cached_rate + out_tok * out_rate) / 1_000_000.0
    return round(cost, 8), True


def is_chat_model(model_id: str) -> bool:
    """Return True if model_id is a standard Chat Completions API model."""
    mid = str(model_id or '').strip().lower()
    if not mid or not re.fullmatch(r'[a-z0-9][a-z0-9._:-]{0,100}', mid):
        return False
    if any(tok in mid for tok in _NON_CHAT_TOKENS):
        return False
    if mid.endswith('-pro') or '-pro-' in mid:
        return False
    return mid.startswith(('gpt-4', 'gpt-5', 'gpt-6', 'o1', 'o3', 'o4', 'chatgpt-4o'))


def supports_vision(model_id: str) -> bool:
    mid = str(model_id or '').strip().lower()
    if mid.startswith(('o3-mini', 'o1-mini')):
        return False
    return mid.startswith(('gpt-4o', 'gpt-4.1', 'gpt-5', 'gpt-6', 'o3', 'o4-mini', 'chatgpt-4o'))


def is_reasoning_model(model_id: str) -> bool:
    return str(model_id or '').strip().lower().startswith(('gpt-5', 'gpt-6', 'o1', 'o3', 'o4'))


def uses_responses_api(model_id: str) -> bool:
    """Use OpenAI's Responses API (/v1/responses) for reasoning models.

    Per official OpenAI API documentation, GPT-5.4+/GPT-6 reasoning models
    (such as gpt-6-luna, gpt-6-sol, gpt-6-astra, gpt-6.2-sol) reject combining
    function tools with active reasoning on /v1/chat/completions (HTTP 400
    invalid_request_error on reasoning_effort), whereas /v1/responses natively
    supports function tools alongside configurable reasoning.effort.
    """
    return is_reasoning_model(model_id)


def supported_reasoning_efforts(model_id: str) -> tuple[str, ...]:
    """Return officially supported reasoning.effort values for a model, or () if non-reasoning."""
    mid = str(model_id or '').strip().lower()
    if not is_reasoning_model(mid):
        return ()
    if mid.startswith(('o1', 'o3', 'o4')):
        return ('low', 'medium', 'high')
    if mid.startswith('gpt-6') and 'astra' in mid:
        return ('low', 'medium', 'high', 'xhigh', 'max')
    if mid.startswith('gpt-6'):
        return ('none', 'minimal', 'low', 'medium', 'high', 'xhigh', 'max')
    if mid.startswith(('gpt-5.2', 'gpt-5.4', 'gpt-5.5', 'gpt-5.6')):
        return ('none', 'minimal', 'low', 'medium', 'high', 'xhigh')
    return ('none', 'minimal', 'low', 'medium', 'high')


def normalize_reasoning_effort(model_id: str, effort: str) -> str | None:
    """Normalize requested reasoning effort for model_id; return None to omit parameter."""
    allowed = supported_reasoning_efforts(model_id)
    if not allowed:
        return None
    clean = str(effort or '').strip().lower()
    if not clean:
        return None
    if clean in allowed:
        return clean
    if clean == 'xhigh' and 'high' in allowed:
        return 'high'
    if clean == 'max':
        return 'xhigh' if 'xhigh' in allowed else ('high' if 'high' in allowed else None)
    if clean == 'minimal' and 'low' in allowed:
        return 'low'
    return None


def recommend_research_model(model_ids):
    """Pick the best economical, high-reliability chat model from accessible account models."""
    available = [str(m).strip() for m in model_ids if is_chat_model(str(m))]
    if not available:
        return ''
    avail_low = {m.lower(): m for m in available}
    for candidate in RECOMMENDED_RESEARCH_ORDER:
        if candidate in avail_low:
            return avail_low[candidate]
    for candidate in RECOMMENDED_RESEARCH_ORDER:
        matches = sorted(m for m in available if m.lower().startswith(candidate + '-'))
        if matches:
            return matches[-1]
    return sorted(available)[0]


def format_model_label(model_id: str, recommended_id: str = '') -> str:
    rates = lookup_pricing(model_id)
    parts = [model_id]
    if model_id == recommended_id:
        parts.append('Önerilen')
    if rates:
        parts.append(f'~${rates[0]:g}/${rates[2]:g} /1M')
    return ' · '.join(parts)


def model_catalog_entries(raw_ids):
    """Filter, sort, and annotate accessible OpenAI chat models for Yaver UI."""
    chat_ids = sorted({str(m).strip() for m in raw_ids if is_chat_model(str(m))})
    recommended = recommend_research_model(chat_ids)
    # Put preferred/economical models near the top while keeping all accessible chat models.
    order_map = {name: idx for idx, name in enumerate(RECOMMENDED_RESEARCH_ORDER)}

    def sort_key(mid: str):
        low = mid.lower()
        if low in order_map:
            return (0, order_map[low], mid)
        for base, idx in order_map.items():
            if low.startswith(base + '-'):
                return (1, idx, mid)
        return (2, 0, mid)

    ordered = sorted(chat_ids, key=sort_key)
    return [
        {
            'id': mid,
            'name': format_model_label(mid, recommended),
            'default': mid == recommended,
            'inputModalities': ['text', 'image'] if supports_vision(mid) else ['text'],
        }
        for mid in ordered
    ], recommended


class OpenAIUsageStore:
    """Thread-safe SQLite ledger for OpenAI API token usage and estimated USD cost."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.Lock()
        self.path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        if self.path.is_symlink():
            raise ValueError('OpenAI kullanım kayıt dosyası sembolik bağlantı olamaz.')
        open_or_recover(self.path, self._init_db, 'Ücretli API harcama kaydı',
                        'Önceki harcama bilinmediği için ücretli OpenAI istekleri durduruldu; '
                        'Ayarlar > Hesaplar bölümünden harcamayı sıfırdan saydırabilirsiniz.')

    @property
    def spend_unknown(self) -> bool:
        """İşaret dosyadan okunur: kurtarmayı bu arada başka bir Yaver süreci yapmış olabilir."""
        return bool(recovered_at(self.path))

    def accept_unknown_spend(self) -> None:
        """Kullanıcı önceki harcamanın bilinmediğini kabul etti: harcama sıfırdan sayılır."""
        if self.spend_unknown:
            acknowledge(self.path)

    def _connect(self):
        conn = connect(self.path)
        conn.execute('PRAGMA journal_mode=WAL')
        return conn

    def _init_db(self):
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    '''CREATE TABLE IF NOT EXISTS calls (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        ts TEXT NOT NULL,
                        model TEXT NOT NULL,
                        response_model TEXT NOT NULL,
                        input_tokens INTEGER NOT NULL,
                        cached_input_tokens INTEGER NOT NULL,
                        output_tokens INTEGER NOT NULL,
                        total_tokens INTEGER NOT NULL,
                        estimated_cost_usd REAL NOT NULL,
                        pricing_known INTEGER NOT NULL,
                        status TEXT NOT NULL,
                        stage TEXT NOT NULL
                    )'''
                )
                conn.commit()
            finally:
                conn.close()
            try:
                os.chmod(self.path, 0o600)
            except OSError:
                pass

    def record(
        self,
        model: str,
        response_model: str = '',
        input_tokens: int = 0,
        output_tokens: int = 0,
        cached_input_tokens: int = 0,
        status: str = 'completed',
        stage: str = '',
    ):
        in_tok = max(0, int(input_tokens or 0))
        cached_tok = min(in_tok, max(0, int(cached_input_tokens or 0)))
        out_tok = max(0, int(output_tokens or 0))
        tot_tok = in_tok + out_tok
        effective_model = response_model or model
        cost_usd, known = estimate_cost_usd(effective_model, in_tok, out_tok, cached_tok)
        if not known and model and model != effective_model:
            cost_usd, known = estimate_cost_usd(model, in_tok, out_tok, cached_tok)
        ts = datetime.now(timezone.utc).isoformat(timespec='seconds')
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    '''INSERT INTO calls
                       (ts, model, response_model, input_tokens, cached_input_tokens,
                        output_tokens, total_tokens, estimated_cost_usd, pricing_known, status, stage)
                       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
                    (
                        ts,
                        str(model or '')[:100],
                        str(response_model or '')[:100],
                        in_tok,
                        cached_tok,
                        out_tok,
                        tot_tok,
                        float(cost_usd),
                        1 if known else 0,
                        str(status or 'completed')[:32],
                        str(stage or '')[:40],
                    ),
                )
                conn.commit()
            finally:
                conn.close()
        return {
            'ts': ts,
            'model': model,
            'response_model': response_model or model,
            'input_tokens': in_tok,
            'cached_input_tokens': cached_tok,
            'output_tokens': out_tok,
            'total_tokens': tot_tok,
            'estimated_cost_usd': cost_usd,
            'pricing_known': known,
            'status': status,
            'stage': stage,
        }

    def summary(self, budget_usd: float = DEFAULT_TEST_BUDGET_USD):
        limit = max(0.05, float(budget_usd or DEFAULT_TEST_BUDGET_USD))
        spend_unknown = self.spend_unknown
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    '''SELECT COUNT(*),
                              COALESCE(SUM(input_tokens), 0),
                              COALESCE(SUM(cached_input_tokens), 0),
                              COALESCE(SUM(output_tokens), 0),
                              COALESCE(SUM(total_tokens), 0),
                              COALESCE(SUM(estimated_cost_usd), 0.0),
                              COALESCE(SUM(CASE WHEN pricing_known = 0 THEN 1 ELSE 0 END), 0)
                       FROM calls'''
                ).fetchone()
                last = conn.execute(
                    '''SELECT ts, model, response_model, input_tokens, cached_input_tokens,
                              output_tokens, total_tokens, estimated_cost_usd, pricing_known, status
                       FROM calls ORDER BY id DESC LIMIT 1'''
                ).fetchone()
            finally:
                conn.close()
        calls, in_t, cached_t, out_t, tot_t, cost, unknown_calls = row
        cost = round(float(cost or 0.0), 6)
        remaining = round(max(0.0, limit - cost), 6)
        last_call = None
        if last:
            last_call = {
                'ts': last[0],
                'model': last[1],
                'response_model': last[2],
                'input_tokens': last[3],
                'cached_input_tokens': last[4],
                'output_tokens': last[5],
                'total_tokens': last[6],
                'estimated_cost_usd': round(float(last[7]), 6),
                'pricing_known': bool(last[8]),
                'status': last[9],
            }
        return {
            'calls': int(calls),
            'input_tokens': int(in_t),
            'cached_input_tokens': int(cached_t),
            'output_tokens': int(out_t),
            'total_tokens': int(tot_t),
            'estimated_cost_usd': cost,
            'budget_usd': round(limit, 2),
            'remaining_usd': remaining,
            'budget_exceeded': cost >= limit or spend_unknown,
            'spend_unknown': spend_unknown,
            'unknown_pricing_calls': int(unknown_calls),
            'last_call': last_call,
        }

    def recent(self, limit: int = 25):
        n = max(1, min(200, int(limit)))
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    '''SELECT ts, model, response_model, input_tokens, cached_input_tokens,
                              output_tokens, total_tokens, estimated_cost_usd, pricing_known, status, stage
                       FROM calls ORDER BY id DESC LIMIT ?''',
                    (n,),
                ).fetchall()
            finally:
                conn.close()
        return [
            {
                'ts': r[0],
                'model': r[1],
                'response_model': r[2],
                'input_tokens': r[3],
                'cached_input_tokens': r[4],
                'output_tokens': r[5],
                'total_tokens': r[6],
                'estimated_cost_usd': round(float(r[7]), 6),
                'pricing_known': bool(r[8]),
                'status': r[9],
                'stage': r[10],
            }
            for r in rows
        ]

    def format_summary(self, budget_usd: float = DEFAULT_TEST_BUDGET_USD) -> str:
        s = self.summary(budget_usd)
        note = ' (tarifesi bilinmeyen çağrı var)' if s['unknown_pricing_calls'] else ''
        return (
            f"OpenAI API kullanımı: {s['calls']} çağrı · "
            f"{s['total_tokens']} token (girdi {s['input_tokens']}, çıktı {s['output_tokens']}) · "
            f"tahmini ${s['estimated_cost_usd']:.4f} / ${s['budget_usd']:.2f} bütçe{note}"
        )
