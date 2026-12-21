"""Bounded text-provider adapters and credential-safe outbound HTTP transport.

URLs and keys are operator/workspace configuration, never model-generated tools.
This module does not execute model output, follow redirects, use proxy variables,
retry inference, or claim that every model behind an adapter supports text chat.
"""
from __future__ import annotations

import http.client
import ipaddress
import json
import math
import os
import queue
import re
import socket
import ssl
import threading
import time
from urllib.parse import quote, urlsplit, urlunsplit

MAX_RESPONSE_BYTES = 512 * 1024
MAX_TEXT_BYTES = 64 * 1024
MAX_REQUEST_BYTES = 96 * 1024
_DNS_SLOTS = threading.BoundedSemaphore(4)
_ADAPTERS = (
    {'id': 'openai', 'label': 'OpenAI-compatible Chat Completions',
     'default_base_url': 'https://api.openai.com/v1', 'discovery': True,
     'credential_hint': 'Bearer API key, or blank for an explicitly trusted local server.'},
    {'id': 'anthropic', 'label': 'Anthropic Messages',
     'default_base_url': 'https://api.anthropic.com/v1', 'discovery': True,
     'credential_hint': 'Anthropic API key; organization-scoped keys may also need a workspace ID.'},
    {'id': 'gemini', 'label': 'Google Gemini generateContent',
     'default_base_url': 'https://generativelanguage.googleapis.com/v1beta', 'discovery': True,
     'credential_hint': 'Gemini Developer API key. Vertex/IAM requires a separate compatible gateway.'},
    {'id': 'ollama', 'label': 'Ollama native chat',
     'default_base_url': 'http://127.0.0.1:11434', 'discovery': True,
     'credential_hint': 'Local Ollama normally needs no key; a proxy can require a Bearer key.'},
)


class ModelProviderError(ValueError):
    """Only fixed, nonsecret messages may cross the HTTP error boundary."""
    MESSAGES = {
        'invalid_configuration': 'Check the model protocol, API base URL, model ID and generation settings.',
        'destination_blocked': 'This model address is not allowed. Use public HTTPS, the GPU bridge, or ask the operator to allow this exact trusted origin.',
        'metadata_blocked': 'Link-local, metadata, multicast and unspecified model destinations are not supported.',
        'dns_failed': 'The model host could not be resolved. Check its address and network availability.',
        'network_busy': 'Model DNS resolution is busy. Try again after pending requests finish.',
        'network_failed': 'The model server could not be reached. Check its endpoint and network availability.',
        'tls_failed': 'The model server did not pass TLS certificate verification.',
        'request_timeout': 'The model request reached its time limit. It may already have run; no automatic retry was made.',
        'redirect_blocked': 'The model endpoint redirected the request. Save the correct final API base URL before retrying.',
        'missing_credential': 'This model protocol needs an API key. Save its credential before testing or generating.',
        'authentication_failed': 'The provider rejected authentication or access. Check the saved key, account permissions and workspace setting.',
        'rate_limited': 'The provider reported a rate or quota limit. Check your provider account before retrying.',
        'provider_rejected': 'The provider rejected this request. Check the adapter, model ID, token parameter and API base URL.',
        'provider_unavailable': 'The provider is unavailable. No automatic inference retry was made.',
        'response_too_large': 'The model response exceeded the supported size. Reduce output tokens or choose a more concise model.',
        'invalid_response': 'The provider returned an unsupported or incomplete text response. Check the protocol and selected model.',
        'output_limit': 'The model stopped at its output limit. Increase the permitted output tokens or request a shorter script.',
        'content_blocked': 'The provider did not return the requested text. Review the prompt and the model account settings.',
        'unsupported_tool_call': 'This connection supports text responses. Select a model that returns text without tool execution.',
        'secret_echo': 'The model server echoed a credential. Its response was discarded; check the model endpoint before continuing.',
    }

    def __init__(self, code):
        self.code = code if code in self.MESSAGES else 'invalid_response'
        self.status = 400
        super().__init__(self.MESSAGES[self.code])


def catalog():
    return {
        'capabilities': ['text_generation'], 'routes': ['director'],
        'task_label': 'Text generation for scripts and storyboards',
        'adapters': [dict(item) for item in _ADAPTERS],
        'presets': [
            {'id': 'compatible', 'name': 'Custom OpenAI-compatible API', 'adapter': 'openai',
             'base_url': '', 'token_parameter': 'max_tokens'},
            {'id': 'openai', 'name': 'OpenAI', 'adapter': 'openai',
             'base_url': 'https://api.openai.com/v1', 'token_parameter': 'max_completion_tokens'},
            {'id': 'anthropic', 'name': 'Anthropic', 'adapter': 'anthropic',
             'base_url': 'https://api.anthropic.com/v1', 'api_version': '2026-10-21'},
            {'id': 'gemini', 'name': 'Google Gemini', 'adapter': 'gemini',
             'base_url': 'https://generativelanguage.googleapis.com/v1beta'},
            {'id': 'ollama', 'name': 'Ollama on my computer/server', 'adapter': 'ollama',
             'base_url': 'http://127.0.0.1:11434'},
            {'id': 'vllm', 'name': 'vLLM on my GPU server', 'adapter': 'openai',
             'base_url': 'http://127.0.0.1:8000/v1', 'token_parameter': 'max_tokens'},
            {'id': 'llamacpp', 'name': 'llama.cpp server', 'adapter': 'openai',
             'base_url': 'http://127.0.0.1:8080/v1', 'token_parameter': 'max_tokens'},
        ],
        'limits': {
            'max_output_tokens': {'min': 128, 'max': 8192, 'default': 4096},
            'timeout_seconds': {'min': 10, 'max': 120, 'default': 90},
            'bridge_token_hours': {'min': 1, 'max': 168, 'default': 24},
            'max_connections': 16, 'max_concurrent_calls': 2,
            'concurrency_scope': 'api_process',
            'max_response_bytes': MAX_RESPONSE_BYTES,
        },
        'network_policy': {'public_https_default': True,
                           'local_requires_operator_allowlist': True,
                           'redirects_allowed': False},
    }


def _integer(value, low, high):
    if type(value) is not int or not low <= value <= high:
        raise ModelProviderError('invalid_configuration')
    return value


def _plain(value, limit, empty=False):
    if (not isinstance(value, str) or len(value) > limit
            or any(ord(char) < 32 or ord(char) == 127 for char in value)):
        raise ModelProviderError('invalid_configuration')
    value = value.strip()
    if not value and not empty:
        raise ModelProviderError('invalid_configuration')
    return value


def normalize_base_url(value):
    """Canonical API root. Network permission is checked at dispatch, not save."""
    value = _plain(value, 2048)
    try:
        parsed = urlsplit(value)
        if (parsed.scheme not in ('https', 'http') or not parsed.hostname
                or parsed.username is not None or parsed.password is not None
                or parsed.query or parsed.fragment or '?' in value or '#' in value
                or '\\' in value or '%' in parsed.netloc):
            raise ValueError()
        host = parsed.hostname.rstrip('.').encode('idna').decode('ascii').lower()
        if not host or any(char.isspace() for char in host):
            raise ValueError()
        try:
            ipaddress.ip_address(host)
        except ValueError:
            if (len(host) > 253 or not re.fullmatch(r'[a-z0-9.-]+', host)
                    or any(not label or len(label) > 63 or label.startswith('-') or label.endswith('-')
                           for label in host.split('.'))):
                raise ValueError()
        port = parsed.port or (443 if parsed.scheme == 'https' else 80)
        if not 1 <= port <= 65535:
            raise ValueError()
        path = parsed.path.rstrip('/')
        if (not re.fullmatch(r'[A-Za-z0-9._~/-]*', path) or '//' in path
                or any(part in ('.', '..') for part in path.split('/'))):
            raise ValueError()
        authority = '[' + host + ']' if ':' in host else host
        if port != (443 if parsed.scheme == 'https' else 80):
            authority += ':' + str(port)
        return urlunsplit((parsed.scheme, authority, path, '', ''))
    except (ValueError, UnicodeError):
        raise ModelProviderError('invalid_configuration') from None


def origin(value):
    parsed = urlsplit(normalize_base_url(value))
    return urlunsplit((parsed.scheme, parsed.netloc, '', '', ''))


def validate_config(data):
    if not isinstance(data, dict):
        raise ModelProviderError('invalid_configuration')
    adapter = data.get('adapter', 'openai')
    transport = data.get('transport', 'direct')
    if adapter not in ('openai', 'anthropic', 'gemini', 'ollama') or transport not in ('direct', 'bridge'):
        raise ModelProviderError('invalid_configuration')
    if transport == 'bridge' and adapter not in ('openai', 'ollama'):
        raise ModelProviderError('invalid_configuration')
    model = _plain(data.get('model'), 240)
    if adapter == 'gemini':
        model = model.removeprefix('models/')
        if not re.fullmatch(r'[A-Za-z0-9._:-]{1,200}', model):
            raise ModelProviderError('invalid_configuration')
    json_mode = data.get('json_mode', False)
    if type(json_mode) is not bool:
        raise ModelProviderError('invalid_configuration')
    token_parameter = data.get('token_parameter', 'max_tokens')
    if token_parameter not in ('max_tokens', 'max_completion_tokens'):
        raise ModelProviderError('invalid_configuration')
    version = _plain(data.get('api_version', '2026-10-21'), 10)
    if not re.fullmatch(r'\d{4}-\d{2}-\d{2}', version):
        raise ModelProviderError('invalid_configuration')
    workspace = _plain(data.get('provider_workspace', ''), 160, empty=True)
    if workspace and not re.fullmatch(r'[A-Za-z0-9_-]+', workspace):
        raise ModelProviderError('invalid_configuration')
    return {
        'transport': transport, 'adapter': adapter, 'model': model,
        'base_url': '' if transport == 'bridge' else normalize_base_url(data.get('base_url')),
        'max_output_tokens': _integer(data.get('max_output_tokens', 4096), 128, 8192),
        'timeout_seconds': _integer(data.get('timeout_seconds', 90), 10, 120),
        'json_mode': json_mode, 'token_parameter': token_parameter,
        'api_version': version, 'provider_workspace': workspace,
    }


def validate_messages(messages):
    if not isinstance(messages, list) or not 1 <= len(messages) <= 16:
        raise ModelProviderError('invalid_configuration')
    result = []
    total = 0
    for item in messages:
        if not isinstance(item, dict) or item.get('role') not in ('system', 'user', 'assistant'):
            raise ModelProviderError('invalid_configuration')
        content = item.get('content')
        if not isinstance(content, str) or not content.strip() or '\x00' in content:
            raise ModelProviderError('invalid_configuration')
        total += len(content.encode('utf-8'))
        if total > MAX_TEXT_BYTES:
            raise ModelProviderError('invalid_configuration')
        result.append({'role': item['role'], 'content': content})
    return result


def _allowed_origins():
    raw = os.getenv('MODEL_ALLOWED_ORIGINS', '')
    if len(raw) > 8192:
        raise ModelProviderError('invalid_configuration')
    entries = [item.strip() for item in raw.split(',') if item.strip()]
    if len(entries) > 32:
        raise ModelProviderError('invalid_configuration')
    result = set()
    for value in entries:
        canonical = normalize_base_url(value)
        if urlsplit(canonical).path:
            raise ModelProviderError('invalid_configuration')
        result.add(canonical)
    return result


def _remaining(deadline):
    value = deadline - time.monotonic()
    if value <= 0:
        raise ModelProviderError('request_timeout')
    return value


def _check_ip(value, trusted):
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        raise ModelProviderError('dns_failed') from None
    if isinstance(address, ipaddress.IPv6Address) and address.ipv4_mapped:
        address = address.ipv4_mapped
    if (address.is_link_local or address.is_multicast or address.is_unspecified
            or address.is_reserved and not address.is_loopback
            or str(address) in ('100.100.100.200', '169.254.169.254', 'fd00:ec2::254')):
        raise ModelProviderError('metadata_blocked')
    if not trusted and not address.is_global:
        raise ModelProviderError('destination_blocked')
    return str(address)


def _resolve(host, port, trusted, deadline):
    try:
        literal = ipaddress.ip_address(host)
    except ValueError:
        literal = None
    if literal is not None:
        _check_ip(host, trusted)
        return host
    if not _DNS_SLOTS.acquire(blocking=False):
        raise ModelProviderError('network_busy')
    answers = queue.Queue(maxsize=1)

    def lookup():
        try:
            values = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
            answers.put((True, [item[4][0] for item in values]))
        except OSError:
            answers.put((False, []))
        finally:
            _DNS_SLOTS.release()

    threading.Thread(target=lookup, daemon=True, name='model-dns').start()
    try:
        success, addresses = answers.get(timeout=_remaining(deadline))
    except queue.Empty:
        raise ModelProviderError('request_timeout') from None
    if not success or not addresses:
        raise ModelProviderError('dns_failed')
    for address in addresses:
        _check_ip(address, trusted)
    # Use a validated literal, preferring IPv4 if both families are returned.
    return sorted(set(addresses), key=lambda value: (':' in value, value))[0]


class _PinnedHTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, host, port, *, address, timeout):
        super().__init__(host, port, timeout=timeout, context=ssl.create_default_context())
        self.address = address

    def connect(self):
        self.sock = socket.create_connection((self.address, self.port), timeout=self.timeout)
        self._opened_socket = self.sock
        self.sock.settimeout(_remaining(self.deadline))
        self.sock = self._context.wrap_socket(self.sock, server_hostname=self.host)
        self._opened_socket = self.sock
        self.sock.settimeout(_remaining(self.deadline))


class _PinnedHTTPConnection(http.client.HTTPConnection):
    def __init__(self, host, port, *, address, timeout):
        super().__init__(host, port, timeout=timeout)
        self.address = address

    def connect(self):
        self.sock = socket.create_connection((self.address, self.port), timeout=self.timeout)
        self._opened_socket = self.sock
        self.sock.settimeout(_remaining(self.deadline))


def request_json(base_url, endpoint, headers, payload=None, *, timeout_seconds=90):
    """One bounded HTTP request to one pinned destination, with no retry."""
    base = normalize_base_url(base_url)
    parsed = urlsplit(base)
    trusted = origin(base) in _allowed_origins()
    if parsed.scheme != 'https' and not trusted:
        raise ModelProviderError('destination_blocked')
    if not isinstance(timeout_seconds, (int, float)) or isinstance(timeout_seconds, bool) or not math.isfinite(timeout_seconds) or not 0 < timeout_seconds <= 120:
        raise ModelProviderError('invalid_configuration')
    if (not isinstance(endpoint, str) or not endpoint.startswith('/') or '//' in endpoint
            or '?' in endpoint or '#' in endpoint or '\\' in endpoint):
        raise ModelProviderError('invalid_configuration')
    deadline = time.monotonic() + timeout_seconds
    port = parsed.port or (443 if parsed.scheme == 'https' else 80)
    address = _resolve(parsed.hostname, port, trusted, deadline)
    raw = None if payload is None else json.dumps(payload, ensure_ascii=False, separators=(',', ':')).encode('utf-8')
    if raw is not None and len(raw) > MAX_REQUEST_BYTES:
        raise ModelProviderError('invalid_configuration')
    cls = _PinnedHTTPSConnection if parsed.scheme == 'https' else _PinnedHTTPConnection
    connection = cls(parsed.hostname, port, address=address, timeout=_remaining(deadline))
    connection.deadline = deadline
    expired = threading.Event()

    def expire():
        expired.set()
        active = getattr(connection, '_opened_socket', None)
        if active is not None:
            try:
                active.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass

    # Socket timeouts alone can be reset by a server that sends one byte at a
    # time. A wall-clock timer bounds headers and body as well as idle waits.
    timer = threading.Timer(_remaining(deadline), expire)
    timer.daemon = True
    timer.start()
    try:
        connection.request('GET' if raw is None else 'POST', parsed.path + endpoint,
                           body=raw, headers={'Accept': 'application/json', 'Accept-Encoding': 'identity',
                                              'Content-Type': 'application/json',
                                              'User-Agent': 'AI-Reels-Studio/2.4', **headers})
        if connection.sock:
            connection.sock.settimeout(_remaining(deadline))
        response = connection.getresponse()
        if 300 <= response.status < 400:
            raise ModelProviderError('redirect_blocked')
        if response.status in (401, 403):
            raise ModelProviderError('authentication_failed')
        if response.status == 429:
            raise ModelProviderError('rate_limited')
        if response.status >= 500:
            raise ModelProviderError('provider_unavailable')
        if not 200 <= response.status < 300:
            raise ModelProviderError('provider_rejected')
        encoding = response.getheader('Content-Encoding', 'identity').strip().lower()
        if encoding not in ('', 'identity'):
            raise ModelProviderError('invalid_response')
        length = response.getheader('Content-Length')
        if length is not None:
            try:
                length_value = int(length)
            except ValueError:
                raise ModelProviderError('invalid_response') from None
            if not 0 <= length_value <= MAX_RESPONSE_BYTES:
                raise ModelProviderError('response_too_large')
        body = bytearray()
        while True:
            remaining = _remaining(deadline)
            if connection.sock:
                connection.sock.settimeout(remaining)
            chunk = response.read1(min(65536, MAX_RESPONSE_BYTES + 1 - len(body)))
            body.extend(chunk)
            if len(body) > MAX_RESPONSE_BYTES:
                raise ModelProviderError('response_too_large')
            if not chunk:
                break
        _remaining(deadline)
        try:
            result = json.loads(body)
        except (ValueError, UnicodeError, RecursionError):
            raise ModelProviderError('invalid_response') from None
        if not isinstance(result, dict):
            raise ModelProviderError('invalid_response')
        return result
    except ModelProviderError:
        raise
    except ssl.SSLError:
        raise ModelProviderError('tls_failed') from None
    except (TimeoutError, socket.timeout):
        raise ModelProviderError('request_timeout') from None
    except (OSError, http.client.HTTPException):
        if expired.is_set() or time.monotonic() >= deadline:
            raise ModelProviderError('request_timeout') from None
        raise ModelProviderError('network_failed') from None
    finally:
        timer.cancel()
        connection.close()


def _headers(config, api_key):
    key = _plain('' if api_key is None else api_key, 8192, empty=True)
    if key and (not key.isascii() or any(char.isspace() for char in key)):
        raise ModelProviderError('invalid_configuration')
    adapter = config['adapter']
    if not key and adapter in ('anthropic', 'gemini'):
        raise ModelProviderError('missing_credential')
    if adapter == 'anthropic':
        value = {'x-api-key': key, 'anthropic-version': config['api_version']}
        if config['provider_workspace']:
            value['anthropic-workspace-id'] = config['provider_workspace']
        return value
    if adapter == 'gemini':
        return {'x-goog-api-key': key}
    return {'Authorization': 'Bearer ' + key} if key else {}


def _text(value, api_key=''):
    if not isinstance(value, str) or not value.strip() or '\x00' in value:
        raise ModelProviderError('invalid_response')
    if len(value.encode('utf-8')) > MAX_TEXT_BYTES:
        raise ModelProviderError('response_too_large')
    if api_key and api_key in value:
        raise ModelProviderError('secret_echo')
    return value.strip()


def generate(config, api_key, messages, *, max_output_tokens=None, timeout_seconds=None):
    cfg = validate_config(config)
    if cfg['transport'] != 'direct':
        raise ModelProviderError('invalid_configuration')
    messages = validate_messages(messages)
    tokens = cfg['max_output_tokens'] if max_output_tokens is None else min(
        cfg['max_output_tokens'], _integer(max_output_tokens, 1, 8192))
    if timeout_seconds is not None and (not isinstance(timeout_seconds, (int, float))
            or isinstance(timeout_seconds, bool) or not math.isfinite(timeout_seconds)
            or not 0 < timeout_seconds <= 120):
        raise ModelProviderError('invalid_configuration')
    deadline = cfg['timeout_seconds'] if timeout_seconds is None else min(cfg['timeout_seconds'], timeout_seconds)
    headers = _headers(cfg, api_key)
    key = _plain('' if api_key is None else api_key, 8192, empty=True)
    adapter, model = cfg['adapter'], cfg['model']
    if adapter == 'openai':
        path = '/chat/completions'
        body = {'model': model, 'messages': messages, 'stream': False,
                cfg['token_parameter']: tokens}
        if cfg['json_mode']:
            body['response_format'] = {'type': 'json_object'}
    elif adapter == 'anthropic':
        path = '/messages'
        body = {'model': model, 'max_tokens': tokens, 'stream': False,
                'messages': [message for message in messages if message['role'] != 'system']}
        system = '\n\n'.join(message['content'] for message in messages if message['role'] == 'system')
        if system:
            body['system'] = system
    elif adapter == 'gemini':
        path = '/models/' + quote(model, safe='') + ':generateContent'
        body = {'contents': [{'role': 'model' if message['role'] == 'assistant' else 'user',
                              'parts': [{'text': message['content']}]}
                             for message in messages if message['role'] != 'system'],
                'generationConfig': {'maxOutputTokens': tokens}}
        system = '\n\n'.join(message['content'] for message in messages if message['role'] == 'system')
        if system:
            body['systemInstruction'] = {'parts': [{'text': system}]}
        if cfg['json_mode']:
            body['generationConfig']['responseMimeType'] = 'application/json'
    else:
        path = '/api/chat'
        body = {'model': model, 'messages': messages, 'stream': False,
                'options': {'num_predict': tokens}}
        if cfg['json_mode']:
            body['format'] = 'json'
    result = request_json(cfg['base_url'], path, headers, body, timeout_seconds=deadline)
    try:
        if adapter == 'openai':
            choice = result['choices'][0]
            if choice.get('finish_reason') == 'length':
                raise ModelProviderError('output_limit')
            message = choice['message']
            if message.get('refusal') or choice.get('finish_reason') == 'content_filter':
                raise ModelProviderError('content_blocked')
            if message.get('tool_calls') or message.get('function_call'):
                raise ModelProviderError('unsupported_tool_call')
            content = message['content']
            if isinstance(content, list):
                content = ''.join(item['text'] for item in content if item.get('type') == 'text')
            return _text(content, key)
        if adapter == 'anthropic':
            if result.get('stop_reason') == 'max_tokens':
                raise ModelProviderError('output_limit')
            if result.get('stop_reason') == 'tool_use':
                raise ModelProviderError('unsupported_tool_call')
            return _text(''.join(item['text'] for item in result['content'] if item.get('type') == 'text'), key)
        if adapter == 'gemini':
            if result.get('promptFeedback', {}).get('blockReason'):
                raise ModelProviderError('content_blocked')
            candidate = result['candidates'][0]
            reason = candidate.get('finishReason', 'STOP')
            if reason == 'MAX_TOKENS':
                raise ModelProviderError('output_limit')
            if reason != 'STOP':
                raise ModelProviderError('content_blocked')
            return _text(''.join(item['text'] for item in candidate['content']['parts']
                                 if 'text' in item and not item.get('thought')), key)
        if result.get('error') or result.get('done') is not True:
            raise ModelProviderError('invalid_response')
        if result.get('done_reason') in ('length', 'max_tokens'):
            raise ModelProviderError('output_limit')
        if result['message'].get('tool_calls'):
            raise ModelProviderError('unsupported_tool_call')
        return _text(result['message']['content'], key)
    except ModelProviderError:
        raise
    except (KeyError, IndexError, TypeError, AttributeError):
        raise ModelProviderError('invalid_response') from None


def discover(config, api_key):
    cfg = validate_config(config)
    if cfg['transport'] != 'direct':
        raise ModelProviderError('invalid_configuration')
    path = '/api/tags' if cfg['adapter'] == 'ollama' else '/models'
    result = request_json(cfg['base_url'], path, _headers(cfg, api_key),
                          timeout_seconds=min(cfg['timeout_seconds'], 30))
    key = _plain('' if api_key is None else api_key, 8192, empty=True)
    items = result.get('models') if cfg['adapter'] in ('ollama', 'gemini') else result.get('data')
    if not isinstance(items, list):
        raise ModelProviderError('invalid_response')
    models = set()
    for item in items[:1000]:
        if not isinstance(item, dict):
            continue
        if cfg['adapter'] == 'gemini' and 'generateContent' not in item.get('supportedGenerationMethods', ['generateContent']):
            continue
        value = item.get('id') if cfg['adapter'] in ('openai', 'anthropic') else item.get('model', item.get('name'))
        if isinstance(value, str) and value.startswith('models/') and cfg['adapter'] == 'gemini':
            value = value[7:]
        if key and isinstance(value, str) and key in value:
            raise ModelProviderError('secret_echo')
        try:
            models.add(_plain(value, 240))
        except ModelProviderError:
            continue
    return [{'id': value} for value in sorted(models)[:100]]
