"""Bound a complete prediction prompt, without recording any supplied text.

The managed llama.cpp server supplies its own chat template and tokenizer. Other
OpenAI-compatible servers fall back to UTF-8 byte accounting plus a template
reserve: deliberately conservative for byte-fallback tokenizers, not a claim
about an arbitrary remote tokenizer. No packages or model weights are loaded.
"""
from __future__ import annotations

import copy
import json
import threading
import time
import urllib.parse
import urllib.request

from .prediction_context import trim_context


_lock = threading.Lock()
_capabilities = {}  # endpoint/model -> expiry, observed context; never prompt text
_RESPONSE_LIMIT = 524288
_TEMPLATE_RESERVE = 128


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        raise ValueError('拒绝模型服务重定向')


def _post_json(opener, url, body, deadline):
    remaining = deadline - time.monotonic()
    if remaining <= 0:
        raise TimeoutError('模型上下文计数超时')
    data = None if body is None else json.dumps(body, ensure_ascii=False).encode('utf-8')
    request = urllib.request.Request(url, data, {'Content-Type': 'application/json'})
    with opener.open(request, timeout=remaining) as response:
        raw = response.read(_RESPONSE_LIMIT + 1)
    if time.monotonic() >= deadline:
        raise TimeoutError('模型上下文计数超时')
    if len(raw) > _RESPONSE_LIMIT:
        raise ValueError('模型上下文计数响应过大')
    result = json.loads(raw)
    if not isinstance(result, dict):
        raise ValueError('模型上下文计数响应无效')
    return result


def _native_count(body, model, deadline):
    """At most one props read per minute and one local request per count.

    Only a server advertising llama.cpp's properties is probed with text. A
    failed capability check backs off for a minute, including on timeout.
    """
    endpoint = urllib.parse.urlsplit(model['endpoint'])
    if (endpoint.scheme != 'http' or endpoint.hostname not in ('127.0.0.1', 'localhost', '::1')
            or endpoint.username or endpoint.password or endpoint.query or endpoint.fragment
            or endpoint.path != '/v1/chat/completions'):
        return None, None, 'unsupported_endpoint'
    origin = urllib.parse.urlunsplit((endpoint.scheme, endpoint.netloc, '', '', ''))
    key = (origin, model['name'])
    now = time.monotonic()
    with _lock:
        cached = _capabilities.get(key)
    if cached and cached[0] > now and not cached[2]:
        return None, cached[1], 'capability_backoff'
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())
    try:
        if not cached or cached[0] <= now:
            props = _post_json(opener, origin + '/props', None, deadline)
            defaults = props.get('default_generation_settings')
            if not isinstance(defaults, dict):
                raise ValueError('模型上下文属性无效')
            context = defaults.get('n_ctx')
            if (type(context) is not int or context < 256 or context > 1048576
                    or not isinstance(props.get('chat_template'), str)):
                raise ValueError('服务未提供本机聊天模板信息')
            # A router's tokenizer may be for another loaded model. Do not use it.
            alias = props.get('model_alias')
            if alias != model['name']:
                raise ValueError('分词器模型标识不匹配')
            cached = (now + 60, context, True)
            with _lock:
                if len(_capabilities) >= 16:
                    _capabilities.clear()
                _capabilities[key] = cached
        # b11756's native count route uses the same OAI parser, chat template,
        # special tokens, and tokenizer as generation. No inference is run.
        count = _post_json(opener, origin + '/v1/chat/completions/input_tokens', body, deadline).get('input_tokens')
        if type(count) is not int or not 0 < count <= 1048576:
            raise ValueError('模型分词响应无效')
        return count, cached[1], ''
    except (OSError, ValueError, KeyError, TypeError, TimeoutError):
        with _lock:
            if len(_capabilities) >= 16:
                _capabilities.clear()
            observed_context = cached[1] if cached else None
            _capabilities[key] = (time.monotonic() + 60, observed_context, False)
        return None, observed_context, 'tokenizer_unavailable'


def _messages(body, prompt):
    body['messages'][1]['content'] = json.dumps(prompt, ensure_ascii=False)


def _byte_count(body):
    # Count the serialized user JSON, system instructions, and role names.
    # Include escaping and field labels; candidate/example lengths alone miss these.
    return sum(len(message['content'].encode('utf-8')) + len(message['role'])
               for message in body['messages'])


def _shrink(body, prompt, target_bytes):
    """Remove old context first; never change the current input or candidate set."""
    background = 'background_context' if 'background_context' in prompt else 'preceding_context'
    original = prompt.get(background, '')
    over = _byte_count(body) - target_bytes
    if over > 0 and original:
        # Find a character budget fitting the complete JSON's UTF-8 byte budget.
        low, high, best = 0, len(original), ''
        while low <= high:
            middle = (low + high) // 2
            prompt[background] = trim_context(original, prompt.get('prefix', '~'), middle)
            _messages(body, prompt)
            if _byte_count(body) <= target_bytes:
                best = prompt[background]
                low = middle + 1
            else:
                high = middle - 1
        prompt[background] = best
        _messages(body, prompt)
    while _byte_count(body) > target_bytes and prompt.get('personal_usage'):
        prompt['personal_usage'].pop()
        if not prompt['personal_usage']:
            del prompt['personal_usage']
        _messages(body, prompt)
    if _byte_count(body) > target_bytes and prompt.get('text_after_caret'):
        right = prompt['text_after_caret']
        # Retain the text immediately after the caret, never its distant end.
        while right and _byte_count(body) > target_bytes:
            right = right[:max(0, len(right) - max(1, (_byte_count(body) - target_bytes) // 3))]
            prompt['text_after_caret'] = right
            _messages(body, prompt)
    return _byte_count(body)


def fit_prompt(body, model, context_tokens, deadline, diagnostics=None):
    """Return a fitted copy; diagnostics contain counts/status only.

    Token probes share at most 150 ms / 15% of the prediction's remaining time.
    Two complete measurements are the maximum. A final native measurement must
    fit; an unverified edit is never described as a token-exact fit. The fallback
    reserves 128 tokens for the template and output is reserved in both modes.
    """
    if type(context_tokens) is not int or not 256 <= context_tokens <= 1048576:
        raise ValueError('模型 token 窗口无效')
    started = time.monotonic()
    probe_deadline = min(deadline, started + min(.15, max(0, deadline - started) * .15))
    result = copy.deepcopy(body)
    prompt = json.loads(result['messages'][1]['content'])
    before_chars = len(prompt.get('background_context', prompt.get('preceding_context', '')))
    output_tokens = result['max_tokens']
    count, observed_context, reason = _native_count(result, model, probe_deadline)
    effective_context = min(context_tokens, observed_context or context_tokens)
    ceiling = effective_context - output_tokens - _TEMPLATE_RESERVE
    mode = 'native_template_tokens' if count is not None else 'utf8_bytes_estimate'
    # Native token overflow: scale the *whole* serialized prompt, not just history.
    if count is not None and count > ceiling:
        target = max(0, int(_byte_count(result) * ceiling / count * .90))
        _shrink(result, prompt, target)
        count, second_context, reason = _native_count(result, model, probe_deadline)
        if second_context:
            effective_context = min(effective_context, second_context)
            ceiling = effective_context - output_tokens - _TEMPLATE_RESERVE
        if count is None or count > ceiling:
            mode = 'utf8_bytes_estimate'
            reason = reason or 'native_fit_requires_fallback'
    if mode == 'utf8_bytes_estimate':
        count = _shrink(result, prompt, ceiling)
    info = dict(mode=mode, reason=reason, context_tokens=effective_context,
                configured_context_tokens=context_tokens, prompt_tokens_or_bytes=count,
                output_tokens=output_tokens, template_reserve_tokens=_TEMPLATE_RESERVE,
                context_chars_before=before_chars,
                context_chars_after=len(prompt.get('background_context', prompt.get('preceding_context', ''))),
                personal_examples=len(prompt.get('personal_usage', [])),
                right_context_chars=len(prompt.get('text_after_caret', '')),
                budget_ms=round((time.monotonic() - started) * 1000, 2),
                fits=count <= ceiling)
    if diagnostics is not None:
        diagnostics.update(info)
    if count > ceiling:
        # Mandatory input/candidates/system already fill the window. Silence is
        # safer than dropping hard matching constraints or sending an overflow.
        raise ValueError('模型窗口不足以保留当前输入与候选约束')
    return result
