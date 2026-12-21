"""Controlled publishing rehearsal: real HTTP/SQLite/FFprobe, simulated providers.

Run ``python scripts/publishing_pilot.py --output validation/publishing-pilot.json``.
The four real adapters and the real provider transport consume an existing 1080p
MP4. A fixture opener answers every provider request; external sockets are denied.
No real accounts, tokens, posts, uploads, billing or email services are contacted.
The live-publishing code path is enabled only inside this isolated fixture scope.
"""
from __future__ import annotations

import argparse
from contextlib import ExitStack
import hashlib
import http.client
import io
import json
import os
from pathlib import Path
import shutil
import socket
import sys
import tempfile
import threading
import time
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit
import uuid

from cryptography.fernet import Fernet

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

CHANNEL = 'UC' + 'p' * 22
MEMBER = 'simulated_member'
PAGE = '12001'
INSTAGRAM = '17840001'
VIDEO = 'SimVideo001'
LI_VIDEO = 'urn:li:video:simulated_video'
LI_POST = 'urn:li:ugcPost:900000000001'
PLATFORMS = ('youtube', 'facebook', 'instagram', 'linkedin')


def redact(value):
    if isinstance(value, dict):
        return {key: '[fixture secret redacted]' if 'token' in key.lower() or key.lower() == 'authorization'
                else redact(item) for key, item in value.items()}
    if isinstance(value, list):
        return [redact(item) for item in value]
    return value


def metadata():
    return {
        'youtube': {'title': 'Simulated studio publishing rehearsal', 'description': 'Controlled provider fixture.',
                    'hashtags': '#Studio', 'visibility': 'private', 'made_for_kids': False,
                    'contains_synthetic_media': True},
        'facebook': {'title': 'Simulated studio reel', 'description': 'Controlled provider fixture.',
                     'hashtags': '#Studio', 'visibility': 'public', 'is_ai_generated': True},
        'instagram': {'title': 'Simulated studio reel', 'description': 'Controlled provider fixture.',
                      'hashtags': '#Studio', 'visibility': 'public', 'share_to_feed': False,
                      'is_ai_generated': True},
        'linkedin': {'title': 'Simulated studio publishing rehearsal', 'description': 'Controlled provider fixture.',
                     'hashtags': '#Studio', 'visibility': 'CONNECTIONS'},
    }


class FixtureReply(io.BytesIO):
    def __init__(self, data=None, status=200, headers=None):
        super().__init__(json.dumps(data or {}).encode())
        self.status = status
        self.headers = headers or {}


class SimulatedProviders:
    """Provider opener double beneath the actual transport and adapter code."""
    def __init__(self):
        self.calls = []
        self.uploads = []
        self.prepared_files = {}
        self.linkedin_size = None
        self.youtube_visibility = 'private'
        self.fail_linkedin_post = False

    def factory(self, provider, on_write=None, **kwargs):
        from provider_common import Transport
        scenario = self
        class Opener:
            def open(self, request, timeout=None):
                return scenario.respond(provider, request)
        class InspectedTransport(Transport):
            def upload(self,method,url,path,**options):
                from publishing import media_info,_filehash
                info=media_info(path)
                prepared={'sha256':_filehash(path),**info}
                previous=scenario.prepared_files.setdefault(provider,prepared)
                if previous!=prepared:raise AssertionError('Prepared media changed between upload parts')
                offset=options.get('offset',0);length=options.get('length') or info['size']-offset
                expected=hashlib.sha256()
                with Path(path).open('rb') as stream:
                    stream.seek(offset);remaining=length
                    while remaining:
                        block=stream.read(min(65536,remaining))
                        if not block:raise AssertionError('Prepared upload range is incomplete')
                        expected.update(block);remaining-=len(block)
                result=super().upload(method,url,path,**options)
                observed=scenario.uploads[-1]
                if observed['provider']!=provider or observed['bytes']!=length or observed['sha256']!=expected.hexdigest():
                    raise AssertionError('Streamed bytes did not match the inspected upload range')
                return result
        return InspectedTransport(provider, on_write=on_write, opener=Opener())

    def respond(self, provider, request):
        parsed = urlsplit(request.full_url)
        query = parse_qs(parsed.query)
        method = request.get_method()
        headers = {key.lower(): value for key, value in request.header_items()}
        body = request.data
        streamed = hasattr(body, 'read')
        entry = {'provider': provider, 'method': method, 'host': parsed.hostname,
                 'path': parsed.path, 'query_fields': sorted(query),
                 'authorization_supplied': 'authorization' in headers}
        if streamed:
            digest = hashlib.sha256(); size = 0
            while True:
                block = body.read(65536)
                if not block:
                    break
                digest.update(block); size += len(block)
            if size != int(headers['content-length']):
                raise AssertionError('Streamed bytes differ from the actual Content-Length')
            entry.update(bytes=size, sha256=digest.hexdigest())
            self.uploads.append(dict(entry))
            payload = None
        else:
            payload = json.loads(body) if body and 'application/json' in headers.get('content-type', '') else None
            if payload is not None:
                entry['payload'] = redact(payload)
        self.calls.append(entry)

        # Server-side target discovery remains real application logic.
        if provider == 'youtube' and method == 'GET' and parsed.path.endswith('/channels'):
            return FixtureReply({'items': [{'id': CHANNEL, 'snippet': {'title': 'Simulated YouTube channel'}}]})
        if provider == 'linkedin' and method == 'GET' and parsed.path == '/v2/userinfo':
            return FixtureReply({'sub': MEMBER, 'name': 'Simulated LinkedIn member'})
        if provider in ('facebook', 'instagram') and method == 'GET' and parsed.path.endswith('/me/accounts'):
            return FixtureReply({'data': [{'id': PAGE, 'name': 'Simulated Facebook Page',
                'tasks': ['CREATE_CONTENT'], 'access_token': 'fixture-page-token',
                'instagram_business_account': {'id': INSTAGRAM, 'username': 'simulated_studio'}}]})

        if provider == 'youtube':
            if method == 'POST' and parsed.path == '/upload/youtube/v3/videos':
                self.youtube_visibility = payload['status']['privacyStatus']
                return FixtureReply(headers={'Location': 'https://www.googleapis.com/upload/youtube/v3/videos?upload_id=fixture'})
            if method == 'PUT' and streamed:
                return FixtureReply({'id': VIDEO, 'snippet': {'channelId': CHANNEL}}, status=201)
            if method == 'GET' and parsed.path == '/youtube/v3/videos':
                return FixtureReply({'items': [{'id': VIDEO, 'snippet': {'channelId': CHANNEL},
                    'status': {'uploadStatus': 'processed', 'privacyStatus': self.youtube_visibility},
                    'processingDetails': {'processingStatus': 'succeeded'}}]})
        if provider == 'linkedin':
            if method == 'POST' and query.get('action') == ['initializeUpload']:
                size = payload['initializeUploadRequest']['fileSizeBytes']; self.linkedin_size = size
                midpoint = size // 2
                return FixtureReply({'value': {'video': LI_VIDEO, 'uploadToken': 'fixture-upload-session',
                    'uploadUrlsExpireAt': int(time.time() * 1000) + 60000,
                    'uploadInstructions': [
                        {'firstByte': 0, 'lastByte': midpoint - 1,
                         'uploadUrl': 'https://www.linkedin.com/dms-uploads/fixture/part-1?signature=fixture'},
                        {'firstByte': midpoint, 'lastByte': size - 1,
                         'uploadUrl': 'https://www.linkedin.com/dms-uploads/fixture/part-2?signature=fixture'}]}})
            if method == 'PUT' and streamed:
                if 'authorization' in headers:
                    raise AssertionError('LinkedIn signed upload received an authorization header')
                return FixtureReply(headers={'ETag': '"fixture-' + parsed.path.rsplit('/', 1)[1] + '"'})
            if method == 'POST' and query.get('action') == ['finalizeUpload']:
                return FixtureReply()
            if method == 'GET' and parsed.path.startswith('/rest/videos/'):
                return FixtureReply({'id': LI_VIDEO, 'owner': 'urn:li:person:' + MEMBER, 'status': 'AVAILABLE'})
            if method == 'POST' and parsed.path == '/rest/posts':
                if self.fail_linkedin_post:
                    raise TimeoutError('Controlled uncertain post acknowledgement')
                return FixtureReply(status=201, headers={'x-restli-id': LI_POST})
        if provider == 'facebook':
            if method == 'POST' and parsed.path.endswith('/video_reels'):
                if payload['upload_phase'] == 'start':
                    return FixtureReply({'video_id': '99001', 'upload_url': 'https://rupload.facebook.com/video-upload/v27.0/99001'})
                return FixtureReply({'success': True})
            if method == 'POST' and streamed:
                return FixtureReply({'success': True})
            if method == 'GET' and parsed.path.endswith('/99001'):
                return FixtureReply({'status': {'video_status': 'ready', 'publishing_phase': {'publish_status': 'published'}}})
        if provider == 'instagram':
            if method == 'POST' and parsed.path.endswith('/media'):
                return FixtureReply({'id': '88001', 'uri': 'https://rupload.facebook.com/ig-api-upload/v27.0/88001'})
            if method == 'POST' and streamed:
                return FixtureReply({'success': True})
            if method == 'GET' and parsed.path.endswith('/88001'):
                return FixtureReply({'status_code': 'FINISHED'})
            if method == 'POST' and parsed.path.endswith('/media_publish'):
                return FixtureReply({'id': '77001'})
            if method == 'GET' and parsed.path.endswith('/77001'):
                return FixtureReply({'id': '77001', 'media_product_type': 'REELS',
                                     'permalink': 'https://www.instagram.com/reel/SIMULATED_PILOT/'})
        raise AssertionError('Unexpected controlled provider request: ' + provider + ' ' + method + ' ' + parsed.path)


class PilotHarness:
    """Isolated real gateway on loopback, with deterministic provider responses."""
    def __init__(self, state=None, live_enabled=True):
        self.state = Path(state) if state else None
        self.live_enabled = live_enabled
        self.remote = SimulatedProviders()
        self.network_blocks = []
        self.http_events = []

    def __enter__(self):
        self.stack = ExitStack()
        try:
            if self.state is None:
                self.state = Path(self.stack.enter_context(tempfile.TemporaryDirectory(prefix='studio-publish-pilot-')))
            self.state.mkdir(parents=True, exist_ok=True, mode=0o700)
            if any(self.state.iterdir()):
                raise ValueError('The rehearsal requires a new empty state directory')
            env = {'PATH': os.getenv('PATH', '/usr/bin:/bin'), 'STUDIO_STATE': str(self.state),
                   'STUDIO_ENV': 'development', 'DATABASE_URL': '', 'MAIL_MODE': 'file', 'MAIL_WORKER': '0',
                   'LOCAL_RENDER_WORKERS': '0', 'PUBLISH_WORKER': '0', 'ENABLE_LIVE_PUBLISH': '0',
                   'BILLING_MODE': 'sandbox', 'STORAGE_DRIVER': 'local', 'SECURE_COOKIE': '0',
                   'REQUIRE_EMAIL_VERIFICATION': '0', 'ADMIN_USER_IDS': '',
                   'SOCIAL_TOKEN_KEY': Fernet.generate_key().decode(), 'LINKEDIN_API_VERSION': '202611',
                   'META_API_VERSION': 'v27.0'}
            for provider in PLATFORMS:
                env[provider.upper() + '_CLIENT_ID'] = 'fixture-client'
                env[provider.upper() + '_CLIENT_SECRET'] = 'fixture-client-secret'
            self.stack.enter_context(patch.dict(os.environ, env, clear=True))
            import gateway
            self.gateway = gateway
            self.stack.enter_context(patch.object(gateway, 'STATE', self.state))
            self.stack.enter_context(patch.object(gateway, 'DB', self.state / 'accounts.sqlite'))
            self.db = gateway.db
            gateway.init_all()
            self.server = gateway.Server(('127.0.0.1', 0), gateway.Handler)
            self.port = self.server.server_address[1]
            self.origin = 'http://127.0.0.1:' + str(self.port)
            os.environ['PUBLIC_ORIGIN'] = self.origin
            original_connect = socket.socket.connect
            original_dns = socket.getaddrinfo
            def blocked():
                self.network_blocks.append('Blocked external network operation')
                raise AssertionError('External networking is forbidden in the simulated publishing rehearsal')
            def connect(sock, address):
                if not isinstance(address, tuple) or address[:2] != ('127.0.0.1', self.port):
                    blocked()
                return original_connect(sock, address)
            def resolve(host, port, *args, **kwargs):
                if host != '127.0.0.1' or int(port) != self.port:
                    blocked()
                return original_dns(host, port, *args, **kwargs)
            self.stack.enter_context(patch.object(socket.socket, 'connect', connect))
            self.stack.enter_context(patch.object(socket, 'getaddrinfo', resolve))
            self.stack.enter_context(patch.object(gateway.social, 'Transport', self.remote.factory))
            # Only now enable the code path; there are no background workers.
            os.environ['ENABLE_LIVE_PUBLISH'] = '1' if self.live_enabled else '0'
            self.thread = threading.Thread(target=self.server.serve_forever, kwargs={'poll_interval': .02}, daemon=True)
            self.thread.start()
            self.expect(200, '/readyz')
            return self
        except BaseException:
            if getattr(self, 'server', None):
                self.server.server_close()
            self.stack.close()
            raise

    def __exit__(self, *args):
        self.server.shutdown(); self.server.server_close(); self.thread.join(timeout=3)
        self.stack.close()

    def call(self, path, body=None, user=None, workspace=None, headers=None):
        request_headers = {'Origin': self.origin, 'Content-Type': 'application/json'}
        if user:
            request_headers['Cookie'] = user['cookie']
        if workspace:
            request_headers['X-Workspace-ID'] = workspace
        request_headers.update(headers or {})
        client = http.client.HTTPConnection('127.0.0.1', self.port, timeout=30)
        try:
            client.request('GET' if body is None else 'POST', path,
                           body=None if body is None else json.dumps(body).encode(), headers=request_headers)
            response = client.getresponse(); raw = response.read()
            value = json.loads(raw) if raw and 'application/json' in response.getheader('Content-Type', '') else raw
            self.http_events.append({'path': urlsplit(path).path, 'method': 'GET' if body is None else 'POST',
                                     'status': response.status})
            return response.status, value, response.headers
        finally:
            client.close()

    def expect(self, status, path, body=None, **kwargs):
        actual, value, _ = self.call(path, body, **kwargs)
        if actual != status:
            raise AssertionError(f'{path} returned {actual}, expected {status}: {value!r}')
        return value

    def register(self, name='owner'):
        with self.db() as c:
            c.execute('DELETE FROM auth_rate_limits')
        status, value, headers = self.call('/auth/register', {'email': name + '@example.test',
                                                          'password': 'Local-pilot-password-123'})
        if status != 200:
            raise AssertionError(value)
        user = {'cookie': headers['Set-Cookie'].split(';', 1)[0]}
        user['id'] = self.expect(200, '/auth/me', user=user)['id']
        return user

    def team(self, owner):
        workspace = self.expect(201, '/api/workspaces/create', {'name': 'Simulated publishing pilot'}, user=owner)['id']
        self.expect(200, '/api/workspaces/switch', {'workspace': workspace}, user=owner)
        return workspace

    def member(self, workspace, role):
        user = self.register(role)
        with self.db() as c:
            c.execute('INSERT INTO workspace_members VALUES(?,?,?,?)', (workspace, user['id'], role, int(time.time())))
        self.expect(200, '/api/workspaces/switch', {'workspace': workspace}, user=user)
        return user

    def source(self, workspace):
        project = uuid.uuid4().hex
        folder = self.state / workspace / 'projects' / project
        folder.mkdir(parents=True)
        shutil.copyfile(ROOT / 'demo' / 'AI-Reels-Studio-v2.1-Demo.mp4', folder / 'video.mp4')
        (folder / 'project.json').write_text(json.dumps({'id': project, 'title': '1080p publishing rehearsal',
            'status': 'ready', 'scenes': ['Existing rendered demo; no render requested by this rehearsal.']}))
        return project

    def connect(self, workspace, providers=PLATFORMS):
        from social import vault, _generation
        with self.db() as c:
            c.execute('BEGIN IMMEDIATE')
            for provider in providers:
                token = vault().encrypt(json.dumps({'access_token': 'fixture-member-token', 'expires_in': 3600}).encode())
                c.execute('INSERT INTO social_connections VALUES(?,?,?,?)', (workspace, provider, token, int(time.time())))
                _generation(c, workspace, provider)

    def discover(self, owner, workspace, providers=PLATFORMS):
        result = {}
        for provider in providers:
            found = self.expect(200, '/api/social/discover', {'provider': provider}, user=owner, workspace=workspace)
            if len(found) != 1:
                raise AssertionError('Expected one controlled destination')
            result[provider] = found[0]['id']
        return result

    def payload(self, project, targets, mode='now', providers=PLATFORMS):
        choices = metadata()
        return {'project': project, 'providers': list(providers), 'metadata': {p: choices[p] for p in providers},
                'targets': {p: targets[p] for p in providers if p in targets}, 'mode': mode, 'consent': mode != 'draft'}

    def pump(self, limit=25):
        from publishing import run_one
        states = []
        for _ in range(limit):
            # Advance only fixture poll scheduling, without waiting fifteen seconds.
            with self.db() as c:
                c.execute("UPDATE publish_delivery SET next_poll=0 WHERE job IN (SELECT id FROM publish_jobs WHERE status='processing')")
            if not run_one(self.db, self.state, transport_factory=self.remote.factory):
                return states
            with self.db() as c:
                states.append({row[0]: row[1] for row in c.execute('SELECT provider,status FROM publish_jobs')})
        raise AssertionError('Controlled publishing queue did not become idle within the rehearsal bound')


def rehearse(output=None):
    with PilotHarness() as pilot:
        owner = pilot.register(); workspace = pilot.team(owner)
        project = pilot.source(workspace); pilot.connect(workspace)
        targets = pilot.discover(owner, workspace)
        payload = pilot.payload(project, targets)
        report = pilot.expect(200, '/api/publish/preflight', payload, user=owner, workspace=workspace)
        if not report['ready'] or (report['media']['width'], report['media']['height']) != (1080, 1920):
            raise AssertionError('The real FFprobe preflight did not pass the demo video')
        headers = {'Idempotency-Key': 'controlled-publishing-pilot-001'}
        created = pilot.expect(201, '/api/publish', payload, user=owner, workspace=workspace, headers=headers)
        repeated = pilot.expect(201, '/api/publish', payload, user=owner, workspace=workspace, headers=headers)
        if created != repeated or len(created['ids']) != 4:
            raise AssertionError('Multi-platform creation was not idempotent')
        transitions = pilot.pump()
        jobs = pilot.expect(200, '/api/publish', user=owner, workspace=workspace)
        expected = {'youtube': 'uploaded_private', 'facebook': 'published', 'instagram': 'published', 'linkedin': 'published'}
        if {item['provider']: item['status'] for item in jobs} != expected:
            raise AssertionError('Unexpected final controlled job states: ' + json.dumps(jobs))
        with pilot.db() as c:
            checkpoints = c.execute('SELECT checkpoint FROM publish_delivery').fetchall()
            approvals = c.execute('SELECT approved_by,approved_at,approval_hash FROM publish_options').fetchall()
        from social import vault
        decoded_checkpoints = [json.loads(vault().decrypt(bytes(row[0]))) for row in checkpoints]
        if {cp.get('provider') for cp in decoded_checkpoints} != set(PLATFORMS):
            raise AssertionError('Encrypted durable checkpoints were not preserved')
        if any(secret in json.dumps(decoded_checkpoints) for secret in ('fixture-member-token', 'fixture-page-token', 'fixture-upload-session')):
            raise AssertionError('A provider credential was persisted in the checkpoint')
        if not all(row[0] == owner['id'] and row[1] and row[2] for row in approvals):
            raise AssertionError('Publishing approval was not durably recorded')
        if pilot.network_blocks:
            raise AssertionError('A provider attempted to use a real external socket')
        for provider in PLATFORMS:
            uploaded = [entry for entry in pilot.remote.uploads if entry['provider'] == provider]
            prepared=pilot.remote.prepared_files[provider]
            if sum(entry['bytes'] for entry in uploaded) != prepared['size']:
                raise AssertionError('The complete inspected MP4 was not streamed for ' + provider)
            if provider in ('youtube','linkedin') and prepared['sha256']!=report['source_sha256']:
                raise AssertionError('Compatible media changed unexpectedly for ' + provider)
        receipt = {
            'version': '2.1.0', 'result': 'passed', 'provider_evidence': 'SIMULATED PROVIDERS ONLY',
            'live_platform_verification': False, 'external_network_calls': 0,
            'scope': 'Real gateway HTTP, role-bound approval, FFprobe, SQLite durable queue, real adapters and transport; fixture provider responses.',
            'source': {'file': 'demo/AI-Reels-Studio-v2.1-Demo.mp4', 'rendered_during_rehearsal': False,
                       'sha256': report['source_sha256'], **report['media']},
            'multi_platform_idempotency': 'Repeated request returned the same four job IDs.',
            'durable_approvals': len(approvals), 'encrypted_checkpoints': len(checkpoints),
            'checkpoints_decrypted_and_validated': len(decoded_checkpoints),
            'poll_clock': 'Fixture next_poll timestamps advanced locally; no provider sleeps or write retries.',
            'queue_transitions': transitions,
            'jobs': [{'provider': item['provider'], 'simulated_state': item['status'],
                      'simulated_remote_id': item['remote_id'], 'simulated_review_url': item['url'],
                      'detail': item['detail']} for item in jobs],
            'prepared_media':pilot.remote.prepared_files,
            'uploads': pilot.remote.uploads, 'provider_calls': pilot.remote.calls, 'http_requests': pilot.http_events,
            'limitations': ['No real OAuth consent, application approval, quota or live provider response was tested.',
                            'LinkedIn post acceptance is simulated; public visibility is not read back.',
                            'The source is a previously rendered 1080p demo, checked by the installed FFprobe.'],
        }
    if output:
        path = Path(output); path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(receipt, ensure_ascii=False, indent=2) + '\n')
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, help='Write a redacted simulated-provider evidence JSON file')
    args = parser.parse_args()
    receipt = rehearse(args.output)
    print(json.dumps({'result': receipt['result'], 'provider_evidence': receipt['provider_evidence'],
                      'live_platform_verification': False, 'platforms': len(receipt['jobs']),
                      'provider_fixture_requests': len(receipt['provider_calls']),
                      'actual_external_network_calls': 0, 'source_resolution': '1080x1920'}, indent=2))


if __name__ == '__main__':
    main()
