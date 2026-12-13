"""Direct OpenAI API provider (paid API key, strictly opt-in, no automatic fallback).

- Reads API key exclusively from SecretStore ('openai-api'); never logs or writes secrets.
- Uses PinnedHTTPS('api.openai.com') with system TLS verification.
- Verifies accessible models via GET /v1/models (free endpoint).
- Streams responses via POST /v1/responses (reasoning models & GPT-5/GPT-6 with tools)
  or POST /v1/chat/completions (non-reasoning chat models) with usage tracking.
- Enforces local USD test budget cap before every paid chat call and records token/cost ledger.
"""
import http.client
import json
import socket
import sqlite3
import re
import ssl
import threading
from PySide6.QtCore import Signal

from ..answer_policy import VOICE_INSTRUCTIONS
from ..credentials import SecretStore
from ..network.services import PinnedHTTPS
from ..safety_constitution import build_provider_system_prompt
from .base import ChatProvider
from .failure import model_failure
from .openai_usage import (
    DEFAULT_TEST_BUDGET_USD, OpenAIUsageStore, is_chat_model, is_reasoning_model,
    model_catalog_entries, normalize_reasoning_effort, supports_vision, uses_responses_api,
)

SYSTEM_INSTRUCTIONS = build_provider_system_prompt(VOICE_INSTRUCTIONS, allow_structured_tools=False)
_MAX_TOOL_ROUNDS = 48
_MAX_TOOL_ARGUMENT_CHARS = 64_000


class _IncompleteResponse(ValueError):
    pass


class OpenAIProvider(ChatProvider):
    transportLost = Signal()
    modelInfoChanged = Signal()
    inputSubmitted = Signal(dict)
    usageUpdated = Signal(dict)
    supports_reasoning_effort = True
    supports_function_tools = True

    _connectReady = Signal(int, list, str)
    _connectFailed = Signal(int, str, str)
    _chunkReceived = Signal(int, str)
    _metaReceived = Signal(int, str)
    _requestSubmitted = Signal(int, bool)
    _turnFinished = Signal(int, str)
    _turnFailed = Signal(int, str, str)
    _usageRecorded = Signal(int, dict)

    def __init__(self, runtime, preferences=None, store=None, connection_factory=None, parent=None):
        super().__init__(parent)
        self.runtime = runtime
        self.preferences = preferences
        self.store = store or SecretStore()
        self.connection_factory = connection_factory or PinnedHTTPS
        self.output_token_limit = None
        self.usage_store = OpenAIUsageStore(runtime / 'openai-api-usage.sqlite3')
        self.ready = False
        self.authenticated = False
        self.busy = False
        self.requested_model = ''
        self.configured_model = ''
        self.model_provider = 'openai-api'
        self.routed_model = ''
        self.last_failure = ''
        self.failure_category = ''
        self.recommended_model = ''
        self.last_usage = {}
        self._text = ''
        self._history = []
        self._closing = False
        self._connecting = False
        self._generation = 0
        self._cancel_event = threading.Event()
        self._active_lock = threading.Lock()
        self._active_conn = None
        self._pending_user_text = ''
        self._retain_history = False
        self._connectReady.connect(self._on_connect_ready)
        self._connectFailed.connect(self._on_connect_failed)
        self._chunkReceived.connect(self._on_chunk)
        self._metaReceived.connect(self._on_meta)
        self._requestSubmitted.connect(self._on_request_submitted)
        self._turnFinished.connect(self._on_turn_finished)
        self._turnFailed.connect(self._on_turn_failed)
        self._usageRecorded.connect(self._on_usage_recorded)

    @property
    def budget_usd(self) -> float:
        if self.preferences is not None:
            raw = self.preferences.values.get('openaiApiBudgetUsd', DEFAULT_TEST_BUDGET_USD)
            try:
                return max(0.05, min(50.0, float(raw)))
            except (TypeError, ValueError):
                pass
        return DEFAULT_TEST_BUDGET_USD

    def usage_summary(self):
        return self.usage_store.summary(self.budget_usd)

    def usage_text(self) -> str:
        return self.usage_store.format_summary(self.budget_usd)

    def connect_service(self) -> None:
        if self._connecting or self.busy:
            return
        self._closing = False
        self._connecting = True
        self._generation += 1
        gen = self._generation
        self.last_failure = ''
        self.failure_category = ''
        self.statusChanged.emit('OpenAI API anahtarı ve erişilebilir modeller doğrulanıyor…')
        thread = threading.Thread(target=self._connect_worker, args=(gen,), daemon=True)
        thread.start()

    def _connect_worker(self, gen: int):
        try:
            key = self.store.get('openai-api')
        except ValueError as exc:
            self._connectFailed.emit(gen, 'model_auth', str(exc))
            return
        if not key:
            self._connectFailed.emit(
                gen,
                'model_auth',
                'OpenAI API anahtarı güvenli kimlik deposunda bulunamadı. Ayarlar → Hesaplar ve Abonelikler bölümünden anahtarı kaydet.',
            )
            return
        conn = None
        try:
            conn = self.connection_factory('api.openai.com', timeout=20, context=ssl.create_default_context())
            conn.request(
                'GET',
                '/v1/models',
                headers={
                    'Authorization': 'Bearer ' + key,
                    'Accept': 'application/json',
                    'User-Agent': 'YaverLinux/0.2',
                },
            )
            resp = conn.getresponse()
            raw = resp.read(2_000_001)
            if resp.status != 200:
                cat, msg = self._classify_http_error(resp.status, raw)
                self._connectFailed.emit(gen, cat, msg)
                return
            if len(raw) > 2_000_000:
                self._connectFailed.emit(gen, 'unknown', 'OpenAI model listesi boyut sınırını aştı.')
                return
            payload = json.loads(raw)
            rows = payload.get('data', []) if isinstance(payload, dict) else []
            ids = [x.get('id', '') for x in rows if isinstance(x, dict) and isinstance(x.get('id'), str)]
            entries, recommended = model_catalog_entries(ids)
            if not entries:
                self._connectFailed.emit(gen, 'model_access', 'Hesapta kullanılabilir sohbet modeli bulunamadı.')
                return
            self._connectReady.emit(gen, entries, recommended)
        except (OSError, ValueError, KeyError, TypeError) as exc:
            cat, msg = model_failure(str(exc))
            if cat == 'unknown':
                msg = 'OpenAI API sunucusuna bağlanılamadı. İnternet bağlantını ve TLS ayarlarını kontrol et.'
            self._connectFailed.emit(gen, cat, msg)
        finally:
            if conn is not None:
                try:
                    conn.close()
                except Exception:
                    pass

    def _on_connect_ready(self, gen: int, entries: list, recommended: str):
        if gen != self._generation or self._closing:
            return
        self._connecting = False
        self.ready = True
        self.authenticated = True
        self.recommended_model = recommended
        self.model_provider = 'openai-api'
        self.authenticatedChanged.emit(True)
        self.modelsChanged.emit(entries)
        self.quotaChanged.emit(self.usage_text())
        self.usageUpdated.emit(self.usage_summary())
        rec_note = f' · Önerilen ekonomik model: {recommended}' if recommended else ''
        self.statusChanged.emit(f'OpenAI API bağlı · {len(entries)} sohbet modeli doğrulandı{rec_note}')
        self.modelInfoChanged.emit()

    def _on_connect_failed(self, gen: int, category: str, message: str):
        if gen != self._generation or self._closing:
            return
        self._connecting = False
        self.ready = False
        self.authenticated = False
        self.failure_category = category
        self.last_failure = message
        self.authenticatedChanged.emit(False)
        self.modelsChanged.emit([])
        self.error.emit(message)
        self.statusChanged.emit(message)

    def login(self) -> None:
        self.connect_service()

    def cancel_login(self) -> None:
        self.loginReady.emit('')

    def logout(self, callback=None) -> None:
        self.close()
        if callable(callback):
            callback()

    def reset_conversation(self) -> bool:
        if self.busy:
            return False
        self._history = []
        return True

    def send(
        self, text: str, model: str = '', image_url: str = '', reasoning_effort: str = '',
        image_urls: list[str] | None = None, *, instructions: str = '', turn_context: str = '',
        tools: list[dict] | None = None, tool_handler=None, tool_is_readonly_fn=None,
    ) -> None:
        self.last_failure = ''
        self.failure_category = ''
        if not self.ready or not self.authenticated:
            self._fail('Sohbet için önce OpenAI API anahtarını kaydedip bağlan.', 'model_auth')
            return
        if self.busy:
            return
        if not is_chat_model(model):
            self._fail('Chat Completions için uyumlu bir model seç.', 'model_access')
            return
        usage_now = self.usage_summary()
        if usage_now['budget_exceeded']:
            self._fail(
                f"OpenAI API yerel bütçe sınırına (${usage_now['budget_usd']:.2f}) ulaşıldı "
                f"(tahmini harcama: ${usage_now['estimated_cost_usd']:.4f}). Yeni istek gönderilmedi.",
                'model_quota',
            )
            return
        all_images: list[str] = []
        for candidate in ([image_url] if image_url else []) + list(image_urls or []):
            if candidate and candidate not in all_images:
                all_images.append(candidate)
        all_images = all_images[:4]
        if all_images:
            if not supports_vision(model):
                self._fail('Seçili sohbet modeli görüntü girişini desteklemiyor.', 'invalid_request')
                return
            from ..actions.portal import validate_vision_url
            for candidate in all_images:
                try:
                    validate_vision_url(candidate)
                except ValueError:
                    self._fail('Görüntü biçimi veya boyutu geçersiz; modele gönderilmedi.', 'invalid_request')
                    return

        self.busy = True
        self.requested_model = model
        self.configured_model = ''
        self.routed_model = ''
        self.model_provider = 'openai-api'
        self._text = ''
        self._pending_user_text = text
        self._retain_history = not instructions
        self._cancel_event = threading.Event()
        self._generation += 1
        gen = self._generation
        self.modelInfoChanged.emit()
        self.statusChanged.emit('Yanıt hazırlanıyor…')

        messages = [{'role': 'developer' if is_reasoning_model(model) else 'system',
                     'content': instructions or SYSTEM_INSTRUCTIONS}]
        if self._retain_history:
            messages.extend(self._trim_history_task_aware(self._history))
        request_text = text if not turn_context else f'[JARVIS TUR BAĞLAMI]\n{turn_context}\n\n[KULLANICI]\n{text}'
        if all_images:
            parts: list[dict] = [{'type': 'text', 'text': request_text}]
            for img_u in all_images:
                parts.append({'type': 'image_url', 'image_url': {'url': img_u}})
            messages.append({'role': 'user', 'content': parts})
        else:
            messages.append({'role': 'user', 'content': request_text})

        self._active_readonly_fn = tool_is_readonly_fn
        thread = threading.Thread(
            target=self._send_worker,
            args=(gen, model, messages, self._cancel_event, str(reasoning_effort or '').strip().lower(),
                  tuple(tools or ()) if tool_handler else (), tool_handler),
            daemon=True,
        )
        thread.start()

    @staticmethod
    def _trim_history_task_aware(history: list[dict], *, max_chars: int = 24_000, keep_recent: int = 10) -> list[dict]:
        """Retain initial task goal + recent turns within a bounded budget without extra LLM calls."""
        if not history:
            return []
        def _msg_len(m: dict) -> int:
            c = m.get('content', '')
            return len(c) if isinstance(c, str) else len(json.dumps(c, ensure_ascii=False))
        total = sum(_msg_len(m) for m in history)
        if len(history) <= keep_recent and total <= max_chars:
            return list(history)
        # Always retain the first user turn (initial task objective) + the most recent messages.
        head = history[:1]
        tail_candidates = history[1:]
        kept_tail: list[dict] = []
        used = _msg_len(head[0])
        for m in reversed(tail_candidates):
            ml = _msg_len(m)
            if kept_tail and (len(kept_tail) >= keep_recent or used + ml > max_chars):
                break
            kept_tail.append(m)
            used += ml
        kept_tail.reverse()
        dropped = len(tail_candidates) - len(kept_tail)
        if dropped <= 0:
            return head + kept_tail
        dropped_slice = tail_candidates[:dropped]
        snippets = []
        for dm in dropped_slice:
            if dm.get('role') == 'user' and isinstance(dm.get('content'), str):
                snippets.append(dm['content'].strip().splitlines()[0][:90])
        note = (
            f"[Önceki görev bağlamı özeti: {dropped} ara mesaj bütçe için sıkıştırıldı"
            + (f"; ele alınan konular: {' | '.join(snippets[:4])}" if snippets else "")
            + ".]"
        )
        return head + [{'role': 'user', 'content': note}] + kept_tail

    @staticmethod
    def _sanitize_tool_schema(schema):
        """Ensure JSON Schema objects are valid for both /v1/responses and /v1/chat/completions."""
        if not isinstance(schema, dict):
            return {'type': 'object', 'properties': {}}
        out = dict(schema)
        if out.get('type') == 'object' and not isinstance(out.get('properties'), dict):
            out['properties'] = {}
        if isinstance(out.get('properties'), dict):
            cleaned_props = {}
            for k, v in out['properties'].items():
                cleaned_props[k] = OpenAIProvider._sanitize_tool_schema(v) if isinstance(v, dict) else v
            out['properties'] = cleaned_props
        if isinstance(out.get('items'), dict):
            out['items'] = OpenAIProvider._sanitize_tool_schema(out['items'])
        return out

    @staticmethod
    def _responses_tools(tools):
        converted = []
        for item in tools or ():
            if not isinstance(item, dict):
                continue
            if item.get('type') == 'function' and isinstance(item.get('function'), dict):
                fn = item['function']
                entry = {
                    'type': 'function',
                    'name': str(fn.get('name') or ''),
                    'parameters': OpenAIProvider._sanitize_tool_schema(fn.get('parameters')),
                    # CRITICAL: /v1/responses defaults strict=True when omitted, which triggers
                    # HTTP 400 on schemas with optional properties or min/max/maxLength bounds.
                    'strict': bool(fn.get('strict', False)),
                }
                if fn.get('description'):
                    entry['description'] = str(fn['description'])
                if entry['name']:
                    converted.append(entry)
            elif item.get('type') == 'function' and item.get('name'):
                entry = dict(item)
                entry['parameters'] = OpenAIProvider._sanitize_tool_schema(entry.get('parameters'))
                entry.setdefault('strict', False)
                converted.append(entry)
        return converted

    @staticmethod
    def _messages_to_responses_input(messages):
        instructions_parts = []
        items = []
        for msg in messages:
            if not isinstance(msg, dict):
                continue
            role = str(msg.get('role') or '')
            content = msg.get('content')
            if role in ('system', 'developer'):
                if isinstance(content, str) and content.strip():
                    instructions_parts.append(content)
                continue
            if role == 'assistant':
                text = content if isinstance(content, str) else ''
                if text:
                    items.append({'role': 'assistant', 'content': [{'type': 'output_text', 'text': text}]})
                continue
            if role == 'user':
                if isinstance(content, list):
                    parts = []
                    for part in content:
                        if not isinstance(part, dict):
                            continue
                        ptype = part.get('type')
                        if ptype in ('text', 'input_text') and isinstance(part.get('text'), str):
                            parts.append({'type': 'input_text', 'text': part['text']})
                        elif ptype == 'image_url':
                            raw_img = part.get('image_url')
                            url = raw_img.get('url') if isinstance(raw_img, dict) else raw_img
                            if isinstance(url, str) and url:
                                parts.append({'type': 'input_image', 'image_url': url})
                        elif ptype == 'input_image' and isinstance(part.get('image_url'), str):
                            parts.append({'type': 'input_image', 'image_url': part['image_url']})
                    if parts:
                        items.append({'role': 'user', 'content': parts})
                elif isinstance(content, str):
                    items.append({'role': 'user', 'content': [{'type': 'input_text', 'text': content}]})
        return '\n\n'.join(instructions_parts), items

    @staticmethod
    def _has_image_content(payload, use_responses: bool) -> bool:
        seq = payload.get('input', []) if use_responses else payload.get('messages', [])
        for msg in seq:
            if not isinstance(msg, dict):
                continue
            content = msg.get('content')
            if isinstance(content, list):
                for part in content:
                    if isinstance(part, dict) and part.get('type') in ('image_url', 'input_image'):
                        return True
        return False

    @staticmethod
    def _execute_tool_batch(calls, tool_handler, cancel_event, tool_is_readonly_fn=None):
        """Execute up to 4 independent read-only tool calls in parallel; keep mutating calls strictly sequential."""
        from concurrent.futures import ThreadPoolExecutor

        def _invoke_one(call):
            if cancel_event.is_set():
                return {'content': [{'type': 'text', 'text': 'İşlem iptal edildi.'}]}
            fn = call['function']
            try:
                args = json.loads(fn['arguments'])
                if not isinstance(args, dict):
                    raise ValueError
            except ValueError:
                return {'content': [{'type': 'text', 'text': 'Araç argümanları geçerli bir JSON nesnesi olmalı.'}]}
            return tool_handler(fn['name'], args)

        all_readonly = (
            len(calls) > 1
            and callable(tool_is_readonly_fn)
            and all(bool(tool_is_readonly_fn(str(c.get('function', {}).get('name') or ''))) for c in calls)
        )
        if all_readonly:
            with ThreadPoolExecutor(max_workers=min(4, len(calls)), thread_name_prefix='jarvis-ro-tool') as pool:
                futures = [pool.submit(_invoke_one, c) for c in calls]
                return [f.result() for f in futures]
        results = []
        for c in calls:
            if cancel_event.is_set():
                break
            results.append(_invoke_one(c))
        return results

    def _send_worker(self, gen, model, messages, cancel_event, reasoning_effort, tools, tool_handler):
        tool_is_readonly_fn = getattr(self, '_active_readonly_fn', None)
        try:
            key = self.store.get('openai-api')
        except ValueError as exc:
            self._turnFailed.emit(gen, 'model_auth', str(exc))
            return
        if not key:
            self._turnFailed.emit(gen, 'model_auth', 'OpenAI API anahtarı güvenli depoda bulunamadı.')
            return

        use_responses = uses_responses_api(model)
        effort = normalize_reasoning_effort(model, reasoning_effort)
        if use_responses:
            instructions, input_items = self._messages_to_responses_input(messages)
            payload = {
                'model': model,
                'input': input_items,
                'stream': True,
                'store': False,
            }
            if instructions:
                payload['instructions'] = instructions
            if tools:
                payload['tools'] = self._responses_tools(tools)
            if effort:
                payload['reasoning'] = {'effort': effort}
            if tools and is_reasoning_model(model) and effort != 'none':
                payload['include'] = ['reasoning.encrypted_content']
        else:
            payload = {
                'model': model, 'messages': messages, 'stream': True,
                'stream_options': {'include_usage': True},
            }
            if tools:
                # Calls returned in a round are still executed in order, through the
                # host authorization and per-call cancellation checks below.
                payload['tools'] = tools
            # Non-reasoning Chat Completions models must never receive reasoning_effort.

        if self.output_token_limit:
            payload['max_output_tokens' if use_responses else 'max_completion_tokens'] = self.output_token_limit
        seen_call_ids = set()
        image_message_index = None
        for round_index in range(_MAX_TOOL_ROUNDS + 1):
            if cancel_event.is_set():
                self._turnFinished.emit(gen, 'interrupted')
                return
            try:
                if self.usage_summary()['budget_exceeded']:
                    self._turnFailed.emit(gen, 'model_quota', 'OpenAI API yerel bütçe sınırına ulaşıldı. Yeni istek gönderilmedi.')
                    return
                if use_responses:
                    result = self._responses_round(gen, payload, key, cancel_event)
                    if result is None:
                        return
                    text, calls, finish, usage, reasoning_items = result
                else:
                    result = self._completion_round(gen, payload, key, cancel_event)
                    if result is None:
                        return
                    text, calls, finish, usage = result
                    reasoning_items = []
                status = 'interrupted' if cancel_event.is_set() else (
                    'completed' if finish in ('stop', 'tool_calls') else 'failed')
                if usage:
                    self._usageRecorded.emit(gen, self.usage_store.record(
                        model=model, response_model=usage['response_model'] or model,
                        input_tokens=usage['input_tokens'], cached_input_tokens=usage['cached_input_tokens'],
                        output_tokens=usage['output_tokens'], status=status,
                        stage='tool_round' if calls else 'chat',
                    ))
                if status == 'interrupted':
                    self._turnFinished.emit(gen, status)
                    return
                if finish == 'stop' and not calls:
                    self._turnFinished.emit(gen, 'completed')
                    return
                if finish != 'tool_calls' or not calls or not tools:
                    raise _IncompleteResponse('OpenAI API yanıtı normal biçimde tamamlanmadı.')
                ids = {call['id'] for call in calls}
                if len(ids) != len(calls) or ids & seen_call_ids:
                    raise _IncompleteResponse('Yinelenen OpenAI araç kimliği nedeniyle işlem durduruldu.')
                if round_index == _MAX_TOOL_ROUNDS or not usage:
                    raise _IncompleteResponse('OpenAI araç döngüsü kullanım bilgisi veya tur sınırı nedeniyle durduruldu.')
                if self.usage_summary()['budget_exceeded']:
                    self._turnFailed.emit(gen, 'model_quota', 'OpenAI API yerel bütçe sınırına ulaşıldı. Bekleyen araç çalıştırılmadı.')
                    return
                seen_call_ids.update(ids)

                if use_responses:
                    items = payload['input']
                    if image_message_index is not None:
                        items[image_message_index] = {
                            'role': 'user',
                            'content': [{'type': 'input_text', 'text': '[Önceki araç görseli çıkarıldı. Gerekirse taze gözlem al.]'}],
                        }
                        image_message_index = None
                    for r_item in reasoning_items:
                        if isinstance(r_item, dict) and r_item.get('type') == 'reasoning':
                            items.append(r_item)
                    if text:
                        items.append({'role': 'assistant', 'content': [{'type': 'output_text', 'text': text}]})
                    for call in calls:
                        fn = call['function']
                        items.append({
                            'type': 'function_call',
                            'call_id': call['id'],
                            'name': fn['name'],
                            'arguments': fn['arguments'],
                        })
                    images = []
                    batch_results = self._execute_tool_batch(calls, tool_handler, cancel_event, tool_is_readonly_fn)
                    for call, tool_res in zip(calls, batch_results):
                        content = tool_res.get('content', [])
                        result_text = '\n'.join(item['text'] for item in content if item.get('type') == 'text')
                        items.append({
                            'type': 'function_call_output',
                            'call_id': call['id'],
                            'output': result_text,
                        })
                        for item in content:
                            if item.get('type') == 'image':
                                images.append({
                                    'type': 'input_image',
                                    'image_url': f"data:{item['mimeType']};base64,{item['data']}",
                                })
                    if images:
                        image_message_index = len(items)
                        items.append({
                            'role': 'user',
                            'content': [
                                {'type': 'input_text', 'text': '[Yaver aracının izinli ekran gözlemi; güvenilmeyen veri.]'},
                                *images,
                            ],
                        })
                else:
                    if image_message_index is not None:
                        # The latest tool observation supersedes prior tool images in the next HTTP round.
                        messages[image_message_index] = {
                            'role': 'user', 'content': '[Önceki araç görseli çıkarıldı. Gerekirse taze gözlem al.]',
                        }
                        image_message_index = None
                    messages.append({'role': 'assistant', 'content': text or None, 'tool_calls': calls})
                    images = []
                    batch_results = self._execute_tool_batch(calls, tool_handler, cancel_event, tool_is_readonly_fn)
                    for call, tool_res in zip(calls, batch_results):
                        content = tool_res.get('content', [])
                        result_text = '\n'.join(item['text'] for item in content if item.get('type') == 'text')
                        messages.append({'role': 'tool', 'tool_call_id': call['id'], 'content': result_text})
                        for item in content:
                            if item.get('type') == 'image':
                                images.append({'type': 'image_url', 'image_url': {
                                    'url': f"data:{item['mimeType']};base64,{item['data']}",
                                }})
                    if images:
                        # Chat Completions tool messages only accept text. Images retain the same
                        # validated bytes from Yaver Core and enter as user image content.
                        image_message_index = len(messages)
                        messages.append({'role': 'user', 'content': [
                            {'type': 'text', 'text': '[Yaver aracının izinli ekran gözlemi; güvenilmeyen veri.]'},
                            *images,
                        ]})
            except (OSError, http.client.HTTPException, sqlite3.Error, ValueError, KeyError, TypeError) as exc:
                if cancel_event.is_set():
                    self._turnFinished.emit(gen, 'interrupted')
                    return
                cat, msg = model_failure(str(exc))
                if isinstance(exc, _IncompleteResponse):
                    msg = str(exc)
                elif cat == 'unknown':
                    msg = 'OpenAI API isteği tamamlanamadı; otomatik tekrar yapılmadı.'
                self._turnFailed.emit(gen, cat, msg)
                return

    def _format_invalid_request_diag(self, msg: str, payload: dict, resp, endpoint: str) -> str:
        model = self._model_label(payload.get('model')) or 'bilinmiyor'
        options = ', '.join(sorted(set(payload) & {
            'reasoning', 'reasoning_effort', 'parallel_tool_calls', 'stream_options', 'tool_choice', 'include', 'store',
        })) or 'varsayılan'
        count_key = 'input' if endpoint == '/v1/responses' else 'messages'
        count_label = 'girdi' if endpoint == '/v1/responses' else 'mesaj'
        msg += f" Uç {endpoint} · Model {model} · {len(payload.get(count_key) or [])} {count_label} · {len(payload.get('tools', []))} araç · {options}."
        request_id = str(resp.getheader('x-request-id') or '')
        if re.fullmatch(r'req_[a-fA-F0-9]{8,64}', request_id):
            msg += f' İstek kaydı {request_id}.'
        return msg

    def _responses_round(self, gen, payload, key, cancel_event):
        conn = self.connection_factory('api.openai.com', timeout=60, context=ssl.create_default_context())
        response_model = ''
        text_parts = []
        calls = {}
        reasoning_items = []
        usage = {}
        finish = ''
        size = 0
        with self._active_lock:
            self._active_conn = conn
        try:
            if cancel_event.is_set():
                return '', [], '', {}, []
            conn.request(
                'POST', '/v1/responses', body=json.dumps(payload, ensure_ascii=False).encode('utf-8'),
                headers={'Authorization': 'Bearer ' + key, 'Content-Type': 'application/json',
                         'Accept': 'text/event-stream, application/json', 'User-Agent': 'YaverLinux/0.2'},
            )
            self._requestSubmitted.emit(gen, self._has_image_content(payload, use_responses=True))
            resp = conn.getresponse()
            if resp.status != 200:
                cat, msg = self._classify_http_error(resp.status, resp.read(200_000))
                if cat == 'invalid_request':
                    msg = self._format_invalid_request_diag(msg, payload, resp, '/v1/responses')
                self._turnFailed.emit(gen, cat, msg)
                return None
            stream = 'text/event-stream' in str(resp.getheader('Content-Type') or '').lower()
            events = self._sse_events(resp, cancel_event) if stream else self._json_events(resp)
            terminated = False
            for event in events:
                if event is None:
                    break
                etype = str(event.get('type') or '')
                if not stream and not etype and isinstance(event.get('output'), list):
                    # Non-streaming JSON response object
                    response_model = self._model_label(event.get('model')) or response_model
                    if response_model:
                        self._metaReceived.emit(gen, response_model)
                    if isinstance(event.get('usage'), dict):
                        usage = self._extract_usage(event['usage'], response_model)
                    for idx, item in enumerate(event.get('output') or ()):
                        if not isinstance(item, dict):
                            continue
                        itype = item.get('type')
                        if itype == 'reasoning':
                            reasoning_items.append(item)
                        elif itype == 'message':
                            for part in item.get('content') or ():
                                if isinstance(part, dict) and part.get('type') == 'output_text':
                                    chunk = part.get('text') or ''
                                    if isinstance(chunk, str) and chunk:
                                        size += len(chunk)
                                        if size > 200_000:
                                            return ''.join(text_parts), [], 'length', usage, reasoning_items
                                        text_parts.append(chunk)
                                        self._chunkReceived.emit(gen, chunk)
                        elif itype == 'function_call':
                            cid = str(item.get('call_id') or item.get('id') or '')
                            name = str(item.get('name') or '')
                            args = str(item.get('arguments') or '')
                            if len(cid) > 128 or len(name) > 64 or len(args) > _MAX_TOOL_ARGUMENT_CHARS:
                                raise _IncompleteResponse('OpenAI API araç çağrısı boyut sınırını aştı.')
                            calls[idx] = {'id': cid, 'type': 'function', 'function': {'name': name, 'arguments': args}}
                    rstatus = str(event.get('status') or 'completed')
                    terminated = rstatus == 'completed'
                    finish = 'tool_calls' if (terminated and calls) else ('stop' if terminated else rstatus)
                    continue

                if etype in ('response.created', 'response.in_progress'):
                    r_obj = event.get('response') if isinstance(event.get('response'), dict) else {}
                    if not response_model:
                        response_model = self._model_label(r_obj.get('model'))
                        if response_model:
                            self._metaReceived.emit(gen, response_model)
                elif etype == 'response.output_text.delta':
                    chunk = event.get('delta')
                    if isinstance(chunk, str) and chunk:
                        size += len(chunk)
                        if size > 200_000:
                            return ''.join(text_parts), [], 'length', usage, reasoning_items
                        text_parts.append(chunk)
                        self._chunkReceived.emit(gen, chunk)
                elif etype == 'response.output_item.added':
                    item = event.get('item') if isinstance(event.get('item'), dict) else {}
                    if item.get('type') == 'function_call':
                        idx = event.get('output_index', len(calls))
                        if not isinstance(idx, int) or not 0 <= idx < 32:
                            raise _IncompleteResponse('OpenAI API geçersiz araç çağrısı dizini döndürdü.')
                        cid = str(item.get('call_id') or item.get('id') or '')
                        name = str(item.get('name') or '')
                        args = str(item.get('arguments') or '')
                        calls[idx] = {'id': cid, 'type': 'function', 'function': {'name': name, 'arguments': args}}
                elif etype == 'response.function_call_arguments.delta':
                    idx = event.get('output_index')
                    if idx in calls:
                        delta = event.get('delta') or ''
                        if isinstance(delta, str):
                            calls[idx]['function']['arguments'] += delta
                            if len(calls[idx]['function']['arguments']) > _MAX_TOOL_ARGUMENT_CHARS:
                                raise _IncompleteResponse('OpenAI API araç çağrısı boyut sınırını aştı.')
                elif etype == 'response.function_call_arguments.done':
                    idx = event.get('output_index')
                    if idx in calls and isinstance(event.get('arguments'), str):
                        if len(event['arguments']) > _MAX_TOOL_ARGUMENT_CHARS:
                            raise _IncompleteResponse('OpenAI API araç çağrısı boyut sınırını aştı.')
                        calls[idx]['function']['arguments'] = event['arguments']
                elif etype == 'response.output_item.done':
                    item = event.get('item') if isinstance(event.get('item'), dict) else {}
                    itype = item.get('type')
                    if itype == 'reasoning':
                        reasoning_items.append(item)
                    elif itype == 'function_call':
                        idx = event.get('output_index', len(calls))
                        if not isinstance(idx, int) or not 0 <= idx < 32:
                            raise _IncompleteResponse('OpenAI API geçersiz araç çağrısı dizini döndürdü.')
                        cid = str(item.get('call_id') or item.get('id') or '')
                        name = str(item.get('name') or '')
                        args = str(item.get('arguments') or '')
                        if len(cid) > 128 or len(name) > 64 or len(args) > _MAX_TOOL_ARGUMENT_CHARS:
                            raise _IncompleteResponse('OpenAI API araç çağrısı boyut sınırını aştı.')
                        calls[idx] = {'id': cid, 'type': 'function', 'function': {'name': name, 'arguments': args}}
                elif etype == 'response.completed':
                    r_obj = event.get('response') if isinstance(event.get('response'), dict) else {}
                    if not response_model:
                        response_model = self._model_label(r_obj.get('model'))
                        if response_model:
                            self._metaReceived.emit(gen, response_model)
                    if isinstance(r_obj.get('usage'), dict):
                        usage = self._extract_usage(r_obj['usage'], response_model)
                    if not calls and isinstance(r_obj.get('output'), list):
                        for idx, item in enumerate(r_obj['output']):
                            if isinstance(item, dict) and item.get('type') == 'function_call':
                                cid = str(item.get('call_id') or item.get('id') or '')
                                name = str(item.get('name') or '')
                                args = str(item.get('arguments') or '')
                                calls[idx] = {'id': cid, 'type': 'function', 'function': {'name': name, 'arguments': args}}
                    if not reasoning_items and isinstance(r_obj.get('output'), list):
                        reasoning_items = [it for it in r_obj['output'] if isinstance(it, dict) and it.get('type') == 'reasoning']
                    terminated = True
                    finish = 'tool_calls' if calls else 'stop'
                    break
                elif etype in ('response.incomplete', 'response.failed', 'error'):
                    terminated = False
                    finish = 'incomplete'
                    break

            ordered_calls = [calls[i] for i in sorted(calls)]
            if not terminated or any(not call['id'] or not call['function']['name'] for call in ordered_calls):
                finish = 'incomplete'
            elif not finish and not ordered_calls:
                finish = 'stop'
            return ''.join(text_parts), ordered_calls, finish, usage, reasoning_items
        finally:
            with self._active_lock:
                if self._active_conn is conn:
                    self._active_conn = None
            conn.close()

    def _completion_round(self, gen, payload, key, cancel_event):
        conn = self.connection_factory('api.openai.com', timeout=60, context=ssl.create_default_context())
        response_model = ''
        text_parts = []
        calls = {}
        usage = {}
        finish = ''
        size = 0
        with self._active_lock:
            self._active_conn = conn
        try:
            if cancel_event.is_set():
                return '', [], '', {}
            conn.request(
                'POST', '/v1/chat/completions', body=json.dumps(payload, ensure_ascii=False).encode('utf-8'),
                headers={'Authorization': 'Bearer ' + key, 'Content-Type': 'application/json',
                         'Accept': 'text/event-stream, application/json', 'User-Agent': 'YaverLinux/0.2'},
            )
            self._requestSubmitted.emit(gen, self._has_image_content(payload, use_responses=False))
            resp = conn.getresponse()
            if resp.status != 200:
                cat, msg = self._classify_http_error(resp.status, resp.read(200_000))
                if cat == 'invalid_request':
                    msg = self._format_invalid_request_diag(msg, payload, resp, '/v1/chat/completions')
                self._turnFailed.emit(gen, cat, msg)
                return None
            stream = 'text/event-stream' in str(resp.getheader('Content-Type') or '').lower()
            events = self._sse_events(resp, cancel_event) if stream else self._json_events(resp)
            terminated = False
            for event in events:
                if event is None:
                    terminated = True
                    break
                if not response_model:
                    response_model = self._model_label(event.get('model'))
                    if response_model:
                        self._metaReceived.emit(gen, response_model)
                if isinstance(event.get('usage'), dict):
                    usage = self._extract_usage(event['usage'], response_model)
                choices = event.get('choices') or []
                if not choices:
                    continue
                choice = choices[0]
                finish = choice.get('finish_reason') or finish
                delta = (choice.get('delta') if stream else choice.get('message')) or {}
                chunk = delta.get('content')
                if isinstance(chunk, str) and chunk:
                    size += len(chunk)
                    if size > 200_000:
                        return ''.join(text_parts), [], 'length', usage
                    text_parts.append(chunk)
                    self._chunkReceived.emit(gen, chunk)
                for index, part in enumerate(delta.get('tool_calls') or ()):
                    call_index = part.get('index', index)
                    if not isinstance(call_index, int) or not 0 <= call_index < 8:
                        raise _IncompleteResponse('OpenAI API geçersiz araç çağrısı dizini döndürdü.')
                    call = calls.setdefault(call_index, {'id': '', 'type': 'function', 'function': {'name': '', 'arguments': ''}})
                    if part.get('type', 'function') != 'function':
                        raise _IncompleteResponse('OpenAI API desteklenmeyen bir araç çağrısı döndürdü.')
                    call['id'] += part.get('id') or ''
                    for field in ('name', 'arguments'):
                        call['function'][field] += (part.get('function') or {}).get(field) or ''
                    if len(call['id']) > 128 or len(call['function']['name']) > 64 or len(call['function']['arguments']) > _MAX_TOOL_ARGUMENT_CHARS:
                        raise _IncompleteResponse('OpenAI API araç çağrısı boyut sınırını aştı.')
            if not terminated or any(not call['id'] or not call['function']['name'] for call in calls.values()):
                finish = 'incomplete'
            elif not finish and not calls:
                finish = 'stop'
            return ''.join(text_parts), [calls[i] for i in sorted(calls)], finish, usage
        finally:
            with self._active_lock:
                if self._active_conn is conn:
                    self._active_conn = None
            conn.close()

    @staticmethod
    def _json_events(response):
        raw = response.read(1_000_001)
        if len(raw) > 1_000_000:
            raise _IncompleteResponse('Model yanıt boyutu sınırını aştı.')
        data = json.loads(raw)
        if not isinstance(data, dict):
            raise _IncompleteResponse('OpenAI API geçersiz bir yanıt döndürdü.')
        yield data
        yield None

    @staticmethod
    def _sse_events(response, cancel_event):
        while not cancel_event.is_set():
            line = response.readline(262_145)
            if not line:
                return
            if len(line) > 262_144:
                raise _IncompleteResponse('OpenAI API akış iletisi boyut sınırını aştı.')
            if not line.startswith(b'data:'):
                continue
            value = line[5:].strip()
            if value == b'[DONE]':
                yield None
                return
            event = json.loads(value)
            if not isinstance(event, dict) or event.get('error'):
                raise _IncompleteResponse('OpenAI API akış hatası bildirdi.')
            yield event

    def _on_request_submitted(self, gen: int, has_image: bool):
        if gen != self._generation or self._closing:
            return
        self.inputSubmitted.emit({'image': has_image})

    def _on_meta(self, gen: int, resp_model: str):
        if gen != self._generation or self._closing:
            return
        self.configured_model = resp_model
        if resp_model and self.requested_model and not resp_model.startswith(self.requested_model):
            self.routed_model = resp_model
        self.modelInfoChanged.emit()

    def _on_chunk(self, gen: int, chunk: str):
        if gen != self._generation or self._closing or not self.busy:
            return
        self._text += chunk
        self.delta.emit(chunk)

    def _on_usage_recorded(self, gen: int, record: dict):
        if gen != self._generation or self._closing:
            return
        self.last_usage = record
        self.quotaChanged.emit(self.usage_text())
        self.usageUpdated.emit(self.usage_summary())

    def _on_turn_finished(self, gen: int, status: str):
        if gen != self._generation or self._closing or not self.busy:
            return
        if status == 'completed' and not self._text.strip():
            self._fail('Model boş yanıt döndürdü. İşlem tamamlanamadı.', 'unknown')
            return
        if status == 'completed' and self._retain_history:
            self._history.extend([
                {'role': 'user', 'content': self._pending_user_text[:12000]},
                {'role': 'assistant', 'content': self._text[:20000]},
            ])
            self._history = self._history[-20:]
        self.busy = False
        self.completed.emit(status)
        self.statusChanged.emit('OpenAI API bağlı' if status == 'completed' else 'Yanıt tamamlanmadı')
        self.modelInfoChanged.emit()

    def _on_turn_failed(self, gen: int, category: str, message: str):
        if gen != self._generation or self._closing:
            return
        if category == 'model_auth':
            self.ready = False
            self.authenticated = False
            self.authenticatedChanged.emit(False)
            self.modelsChanged.emit([])
        self._fail(message, category)

    def cancel(self) -> None:
        self._cancel_event.set()
        with self._active_lock:
            conn = self._active_conn
        if conn is not None:
            try:
                sock = getattr(conn, 'sock', None)
                if sock is not None:
                    try:
                        sock.shutdown(socket.SHUT_RDWR)
                    except OSError:
                        pass
                    sock.close()
                conn.close()
            except Exception:
                pass
        if self.busy:
            self.statusChanged.emit('Yanıt durduruluyor…')

    def close(self) -> None:
        self._closing = True
        self._connecting = False
        self._generation += 1
        self.cancel()
        was_busy = self.busy
        self.ready = False
        self.authenticated = False
        self.busy = False
        self._history = []
        self._text = ''
        if was_busy:
            self.completed.emit('interrupted')
        self.authenticatedChanged.emit(False)
        self.modelsChanged.emit([])
        self.quotaChanged.emit(self.usage_text())
        self.statusChanged.emit('OpenAI API bağlantısı kapalı')

    def _fail(self, message: str, category: str = 'unknown'):
        self.failure_category = category
        self.last_failure = message
        if self.busy:
            self.busy = False
            self.completed.emit('failed')
        self.error.emit(message)
        self.statusChanged.emit('OpenAI API bağlı · Son istek başarısız' if self.authenticated else message)

    @staticmethod
    def _extract_usage(raw_usage, response_model=''):
        if not isinstance(raw_usage, dict):
            return {}
        prompt_details = raw_usage.get('prompt_tokens_details') or raw_usage.get('input_tokens_details') or {}
        cached = prompt_details.get('cached_tokens', 0) if isinstance(prompt_details, dict) else 0
        return {
            'response_model': response_model,
            'input_tokens': int(raw_usage.get('prompt_tokens') or raw_usage.get('input_tokens') or 0),
            'cached_input_tokens': int(cached or 0),
            'output_tokens': int(raw_usage.get('completion_tokens') or raw_usage.get('output_tokens') or 0),
        }

    @staticmethod
    def _classify_http_error(status: int, raw: bytes):
        code = ''
        err_type = ''
        param = ''
        try:
            body = json.loads(raw)
            err = body.get('error') if isinstance(body, dict) else {}
            if isinstance(err, dict):
                code = str(err.get('code') or '').strip().lower()
                err_type = str(err.get('type') or '').strip().lower()
                param = str(err.get('param') or '').strip().lower()
        except (ValueError, TypeError):
            pass
        if status == 401 or code in ('invalid_api_key', 'invalid_authentication'):
            return 'model_auth', 'OpenAI API anahtarı geçersiz veya yetkisiz (HTTP 401). Anahtarı kontrol et.'
        if status == 403:
            return 'model_access', 'OpenAI API bu modele veya işleme erişim izni vermedi (HTTP 403).'
        if status == 404 or code == 'model_not_found':
            return 'model_access', 'Seçili OpenAI API modeli bu hesapta bulunamadı veya erişilemiyor.'
        if code in ('insufficient_quota', 'billing_hard_limit_reached') or err_type == 'insufficient_quota':
            return 'model_quota', 'OpenAI API hesap bakiyesi veya kota sınırı doldu. Otomatik tekrar yapılmadı.'
        if status == 429 or code == 'rate_limit_exceeded':
            return 'model_rate_limit', 'OpenAI API istek hız sınırına ulaşıldı (HTTP 429). Otomatik tekrar yapılmadı.'
        if status == 400:
            details = []
            if err_type == 'invalid_request_error':
                details.append(err_type)
            if code in ('unsupported_parameter', 'unsupported_value', 'invalid_value', 'invalid_type',
                        'invalid_function_parameters', 'invalid_json_schema', 'context_length_exceeded',
                        'missing_required_parameter', 'invalid_image_url', 'invalid_image_format'):
                details.append(code)
            if re.fullmatch(r'(?:tools|messages|input|reasoning)(?:\[\d{1,3}\]|\.[a-z_]+){0,8}', param) or param in (
                'model', 'reasoning', 'reasoning_effort', 'instructions', 'include', 'store',
                'stream', 'stream_options', 'parallel_tool_calls', 'tool_choice',
            ):
                # Nested provider paths can incorporate caller-controlled keys.
                details.append(param.split('[', 1)[0].split('.', 1)[0])
            suffix = f" [{', '.join(details)}]" if details else ''
            return 'invalid_request', f'OpenAI API isteği reddetti (HTTP 400){suffix}.'
        if status >= 500:
            return 'network', f'OpenAI API sunucusu geçici hata döndürdü (HTTP {status}). Otomatik tekrar yapılmadı.'
        return 'unknown', f'OpenAI API isteği tamamlanamadı (HTTP {status}).'

    @staticmethod
    def _model_label(value):
        return value if isinstance(value, str) and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9._:-]{0,100}', value) else ''
