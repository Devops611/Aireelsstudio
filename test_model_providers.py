"""Protocol and transport tests using local HTTP; no paid provider is called."""
import contextlib
import http.server
import json
import os
import socket
import threading
import time
import unittest
from unittest.mock import patch, Mock

import director
import model_providers as providers


class ModelFixture:
    """A deterministic protocol server, never evidence of model intelligence."""
    def __init__(self):
        self.requests = []
        self.status = 200
        self.headers = {}
        self.response = None
        self.slow = False
        self.gate = None
        owner = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass

            def do_GET(self):
                self.handle_model(None)

            def do_POST(self):
                raw = self.rfile.read(int(self.headers.get('Content-Length', 0)))
                self.handle_model(json.loads(raw))

            def handle_model(self, body):
                owner.requests.append({'path': self.path, 'body': body,
                                       'headers': {k.lower(): v for k, v in self.headers.items()}})
                if owner.gate is not None:
                    owner.gate.wait(3)
                result = owner.response
                if result is None:
                    result = owner.default(self.path, body)
                raw = result if isinstance(result, bytes) else json.dumps(result).encode()
                self.send_response(owner.status)
                self.send_header('Content-Type', 'application/json')
                if 'Content-Length' not in owner.headers:
                    self.send_header('Content-Length', str(len(raw)))
                for key, value in owner.headers.items():
                    self.send_header(key, value)
                self.end_headers()
                try:
                    if owner.slow:
                        for byte in raw:
                            self.wfile.write(bytes([byte])); self.wfile.flush()
                            time.sleep(0.03)
                    else:
                        self.wfile.write(raw)
                except (BrokenPipeError, ConnectionResetError):
                    pass

        self.server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        self.server.daemon_threads = True
        self.origin = 'http://127.0.0.1:' + str(self.server.server_port)
        self.thread = threading.Thread(target=self.server.serve_forever, kwargs={'poll_interval': .01}, daemon=True)

    @staticmethod
    def storyboard():
        return json.dumps({'scenes': [{'narration': 'Make one small idea clear.',
                                      'transition': 'fade', 'visual': 'orbit'}]})

    def default(self, path, body):
        if body is None:
            if path.endswith('/api/tags'):
                return {'models': [{'name': 'fixture-model'}]}
            if path.startswith('/v1beta'):
                return {'models': [{'name': 'models/fixture-model', 'supportedGenerationMethods': ['generateContent']}]}
            return {'data': [{'id': 'fixture-model'}]}
        text = self.storyboard()
        if path.endswith('/chat/completions'):
            return {'choices': [{'finish_reason': 'stop', 'message': {'role': 'assistant', 'content': text}}]}
        if path.endswith('/messages'):
            return {'stop_reason': 'end_turn', 'content': [{'type': 'text', 'text': text}]}
        if path.endswith(':generateContent'):
            return {'candidates': [{'finishReason': 'STOP', 'content': {'parts': [{'text': text}]}}]}
        return {'done': True, 'done_reason': 'stop', 'message': {'role': 'assistant', 'content': text}}

    def config(self, adapter='openai', **changes):
        return dict(adapter=adapter, transport='direct',
                    base_url=self.origin + ('/v1beta' if adapter == 'gemini' else '' if adapter == 'ollama' else '/v1'),
                    model='fixture-model', **changes)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *args):
        self.server.shutdown(); self.server.server_close(); self.thread.join(2)


class ModelProviderTests(unittest.TestCase):
    def setUp(self):
        self.fixture = ModelFixture().__enter__()
        self.addCleanup(self.fixture.__exit__)
        self.environment = patch.dict(os.environ, {'MODEL_ALLOWED_ORIGINS': self.fixture.origin})
        self.environment.start(); self.addCleanup(self.environment.stop)
        self.messages = [{'role': 'system', 'content': 'Return a JSON storyboard.'},
                         {'role': 'user', 'content': 'Explain a small creative idea.'}]

    def error(self, code, fn, *args, **kwargs):
        with self.assertRaises(providers.ModelProviderError) as caught:
            fn(*args, **kwargs)
        self.assertEqual(caught.exception.code, code)
        return str(caught.exception)

    def test_four_native_protocols_reach_the_real_director(self):
        for adapter in ('openai', 'anthropic', 'gemini', 'ollama'):
            cfg = self.fixture.config(adapter, json_mode=True, token_parameter='max_completion_tokens')
            def generate(messages, **kwargs):
                return providers.generate(cfg, 'fixture-private-key', messages, **kwargs)
            plan = director.plan({'provider': 'connection', 'topic': 'Creative ideas', 'duration': 17}, generate=generate)
            self.assertEqual(plan['scenes'][0]['narration'], 'Make one small idea clear.')
            self.assertEqual(plan['target_seconds'], 17)
            request = self.fixture.requests[-1]
            self.assertNotIn('fixture-private-key', request['path'])
            self.assertNotIn('fixture-private-key', json.dumps(request['body']))
            if adapter == 'openai':
                self.assertEqual(request['body']['max_completion_tokens'], 4096)
                self.assertNotIn('max_tokens', request['body'])
                self.assertEqual(request['body']['response_format'], {'type': 'json_object'})
                self.assertFalse(request['body']['stream'])
            elif adapter == 'anthropic':
                self.assertIn('system', request['body'])
                self.assertTrue(all(x['role'] != 'system' for x in request['body']['messages']))
                self.assertEqual(request['headers']['anthropic-version'], '2026-10-21')
                self.assertNotIn('authorization', request['headers'])
            elif adapter == 'gemini':
                self.assertEqual(request['headers']['x-goog-api-key'], 'fixture-private-key')
                self.assertEqual(request['body']['generationConfig']['responseMimeType'], 'application/json')
                self.assertIn('systemInstruction', request['body'])
            else:
                self.assertFalse(request['body']['stream'])
                self.assertEqual(request['body']['options']['num_predict'], 4096)
                self.assertEqual(request['body']['format'], 'json')

    def test_model_discovery_is_explicit_and_bounded(self):
        for adapter in ('openai', 'anthropic', 'gemini', 'ollama'):
            self.assertEqual(providers.discover(self.fixture.config(adapter), 'private-key'), [{'id': 'fixture-model'}])
        self.fixture.response = {'data': [{'id': f'model-{i:04}'} for i in range(2000)] + [{'id': None}]}
        self.assertEqual(len(providers.discover(self.fixture.config(), '')), 100)

    def test_private_http_needs_exact_operator_origin(self):
        with patch.dict(os.environ, {'MODEL_ALLOWED_ORIGINS': ''}):
            self.error('destination_blocked', providers.generate, self.fixture.config(), '', self.messages)
        self.assertEqual(self.fixture.requests, [])
        with patch.dict(os.environ, {'MODEL_ALLOWED_ORIGINS': self.fixture.origin + '/v1'}):
            self.error('invalid_configuration', providers.generate, self.fixture.config(), '', self.messages)

    def test_metadata_and_linklocal_remain_blocked_with_allowlist(self):
        for address in ('169.254.169.254', '100.100.100.200', '0.0.0.0', '224.0.0.1', 'fe80::1',
                        'fd00:ec2::254', 'fd00:0ec2:0:0:0:0:0:0254'):
            with self.subTest(address=address):
                self.error('metadata_blocked', providers._check_ip, address, True)

    def test_mixed_dns_answers_are_rejected_before_dispatch(self):
        values = [(socket.AF_INET, socket.SOCK_STREAM, 6, '', (ip, 443)) for ip in ('8.8.8.8', '127.0.0.1')]
        with patch('model_providers.socket.getaddrinfo', return_value=values):
            self.error('destination_blocked', providers._resolve, 'model.example.test', 443, False, time.monotonic()+2)
        self.assertEqual(self.fixture.requests, [])

    def test_tls_pins_validated_ip_and_keeps_original_sni(self):
        fake_socket, context = Mock(), Mock()
        context.wrap_socket.return_value = fake_socket
        with patch('model_providers.ssl.create_default_context', return_value=context), patch('model_providers.socket.create_connection', return_value=fake_socket) as connect:
            conn = providers._PinnedHTTPSConnection('models.example.test', 443, address='8.8.8.8', timeout=2)
            conn.deadline = time.monotonic()+2
            conn.connect()
            self.assertEqual(connect.call_args.args[0], ('8.8.8.8', 443))
            self.assertEqual(context.wrap_socket.call_args.kwargs['server_hostname'], 'models.example.test')
            conn.close()

    def test_ambient_proxies_do_not_receive_credentials(self):
        with patch.dict(os.environ, {'HTTP_PROXY': 'http://127.0.0.1:1', 'HTTPS_PROXY': 'http://127.0.0.1:1', 'ALL_PROXY': 'http://127.0.0.1:1', 'NO_PROXY': ''}):
            providers.generate(self.fixture.config(), 'private-key', self.messages)
        self.assertEqual(len(self.fixture.requests), 1)

    def test_redirect_is_not_followed_and_inference_is_not_retried(self):
        self.fixture.status = 307
        self.fixture.headers = {'Location': 'http://169.254.169.254/secret'}
        self.error('redirect_blocked', providers.generate, self.fixture.config(), 'private-key', self.messages)
        self.assertEqual(len(self.fixture.requests), 1)

    def test_error_bodies_never_cross_the_boundary(self):
        for status, code in ((401, 'authentication_failed'), (403, 'authentication_failed'), (429, 'rate_limited'), (500, 'provider_unavailable'), (400, 'provider_rejected')):
            self.fixture.status, self.fixture.response = status, b'PRIVATE-UPSTREAM-KEY AND INTERNAL ERROR'
            message = self.error(code, providers.generate, self.fixture.config(), 'private-key', self.messages)
            self.assertNotIn('PRIVATE', message)
        self.assertEqual(len(self.fixture.requests), 5)

    def test_successful_response_cannot_echo_normalized_runtime_key(self):
        self.fixture.response = {'choices': [{'message': {'content': 'A private-key leaked here.'}}]}
        message = self.error('secret_echo', providers.generate, self.fixture.config(), '  private-key  ', self.messages)
        self.assertNotIn('private-key', message)
        self.fixture.response = {'data': [{'id': 'model-private-key'}]}
        self.error('secret_echo', providers.discover, self.fixture.config(), '  private-key  ')

    def test_response_limits_and_encoding_are_enforced(self):
        self.fixture.headers = {'Content-Length': str(providers.MAX_RESPONSE_BYTES + 1)}
        self.error('response_too_large', providers.generate, self.fixture.config(), '', self.messages)
        self.fixture.headers = {'Content-Encoding': 'gzip'}
        self.error('invalid_response', providers.generate, self.fixture.config(), '', self.messages)
        self.fixture.headers = {}
        self.fixture.response = b'x' * (providers.MAX_RESPONSE_BYTES + 1)
        self.error('response_too_large', providers.generate, self.fixture.config(), '', self.messages)

    def test_slow_drip_has_wall_clock_deadline(self):
        self.fixture.slow = True
        start = time.monotonic()
        self.error('request_timeout', providers.generate, self.fixture.config(), '', self.messages, timeout_seconds=.15)
        self.assertLess(time.monotonic()-start, .8)
        self.assertEqual(len(self.fixture.requests), 1)

    def test_refusals_tools_and_truncation_are_not_valid_storyboards(self):
        for finish, message, code in (
            ('length', {'content': '{}'}, 'output_limit'),
            ('content_filter', {'content': '{}'}, 'content_blocked'),
            ('stop', {'content': '{}', 'tool_calls': [{'function': 'shell'}]}, 'unsupported_tool_call')):
            self.fixture.response = {'choices': [{'finish_reason': finish, 'message': message}]}
            self.error(code, providers.generate, self.fixture.config(), '', self.messages)
        self.fixture.response = {'choices': [{'message': {'content': 'x'*(providers.MAX_TEXT_BYTES+1)}}]}
        self.error('response_too_large', providers.generate, self.fixture.config(), '', self.messages)

    def test_invalid_config_never_contacts_endpoint(self):
        for changes in ({'base_url': self.fixture.origin+'?key=secret'}, {'base_url': 'https://key@example.com/v1'},
                        {'base_url': self.fixture.origin+'/../v1'}, {'base_url': 'file:///etc/passwd'},
                        {'max_output_tokens': True}, {'timeout_seconds': 121}, {'json_mode': 'true'},
                        {'model': 'bad\nmodel'}, {'adapter': 'unknown'}):
            cfg = dict(self.fixture.config(), **changes)
            self.error('invalid_configuration', providers.generate, cfg, '', self.messages)
        for deadline in (float('nan'), float('inf'), 0, -1, True):
            self.error('invalid_configuration', providers.generate, self.fixture.config(), '', self.messages, timeout_seconds=deadline)
        self.error('invalid_configuration', providers.generate, self.fixture.config(), False, self.messages)
        self.error('invalid_configuration', providers.generate, self.fixture.config(), 'বাংলা-key', self.messages)
        self.assertEqual(self.fixture.requests, [])

    def test_director_requires_validated_structured_scenes(self):
        base = {'provider': 'connection', 'topic': 'Creative idea', 'duration': 17}
        with self.assertRaises(ValueError):
            director.plan(base)
        for text in ('not json', '{"scenes": []}', '{"scenes": [{"narration": "hello", "visual": "shell", "transition":"fade"}]}'):
            with self.assertRaises(ValueError):
                director.plan(base, generate=lambda *_args, **_kwargs: text)
        valid = '```json\n' + self.fixture.storyboard() + '\n```'
        self.assertEqual(director.plan(base, generate=lambda *_args, **_kwargs: valid)['source'], 'connection')
        with self.assertRaises(ValueError):
            director.plan(dict(base, duration=241), generate=lambda *_args, **_kwargs: self.fixture.storyboard())


if __name__ == '__main__':
    unittest.main()
