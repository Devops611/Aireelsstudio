"""Real authenticated HTTP and bridge-process regressions, local inference fixtures.

No live provider/GPU/account is used. This tests application wiring and protocol
behavior; the separate acceptance script also renders an actual 1080p video.
"""
import concurrent.futures
import io
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
import unittest
import zipfile

import test_v20_http as prior
from test_model_providers import ModelFixture


class ModelHTTP(unittest.TestCase):
    def setUp(self):
        self.fixture = ModelFixture().__enter__()
        self.addCleanup(self.fixture.__exit__)
        self.h = prior.V20HTTP(methodName='runTest')
        self.h.setUp()
        self.addCleanup(self.h.doCleanups)
        self.addCleanup(self.h.tearDown)
        self.h.restart(MODEL_ALLOWED_ORIGINS=self.fixture.origin)
        self.owner = self.h.register('model-owner', verified=True)

    def request(self, status, path, payload=None, **options):
        options.setdefault('user', self.owner)
        return self.h.expect(status, path, payload, **options)

    def save(self, adapter='openai', **changes):
        body = dict(self.fixture.config(adapter), name='My connected model', api_key='fixture-private-key')
        body.update(changes)
        return self.request(200, '/api/models/connections', body)['connection']

    def select(self, connection):
        current = self.request(200, '/api/models/route')['route']
        return self.request(200, '/api/models/route', {'connection_id': connection['id'],
            'connection_revision': connection['revision'], 'expected_revision': current['revision']})['route']

    def plan_input(self, **changes):
        route = self.request(200, '/api/models/route')['route']
        result = dict(provider='connection', topic='A useful creative idea', duration=17,
                      model_route_revision=route['revision'], model_connection_revision=route['connection_revision'])
        result.update(changes)
        return result

    def action(self, connection, action, **extra):
        return self.request(200, '/api/models/action', {'id': connection['id'],
                            'expected_revision': connection['revision'], 'action': action, **extra})

    def cancel(self, job):
        self.request(200, '/api/jobs/action', {'id': job['id'], 'action': 'cancel'})

    def test_all_four_adapters_discover_test_and_generate_through_authenticated_gateway(self):
        for adapter in ('openai', 'anthropic', 'gemini', 'ollama'):
            with self.subTest(adapter=adapter):
                saved = self.save(adapter)
                self.assertEqual(saved['test']['status'], 'never')
                found = self.action(saved, 'discover')['connection']
                self.assertEqual(found['discovery']['models'], [{'id': 'fixture-model'}])
                tested = self.action(saved, 'test')['connection']
                self.assertEqual(tested['test']['status'], 'passed')
                self.select(tested)
                result = self.request(200, '/api/plan', self.plan_input())
                self.assertEqual(result['source'], 'connection')
                self.assertEqual(result['scenes'][0]['narration'], 'Make one small idea clear.')
                self.assertEqual(result['model_source']['adapter'], adapter)
                self.assertEqual(result['model_source']['connection_id'], saved['id'])
                self.assertEqual(result['target_seconds'], 17)
                self.assertNotIn('fixture-private-key', json.dumps(result))
        public = self.request(200, '/api/models/connections')
        self.assertNotIn('fixture-private-key', json.dumps(public))
        self.assertNotIn('api_key', json.dumps(public))
        with self.h.db() as c:
            blobs = c.execute('SELECT secret FROM model_connections').fetchall()
        self.assertTrue(all(b'fixture-private-key' not in bytes(row[0]) for row in blobs))

    def test_connection_bound_duration_batch_and_project_provenance(self):
        saved = self.save(); self.select(saved)
        plan = self.request(200, '/api/plan', self.plan_input(duration=240, pacing_mode='natural'))
        self.assertEqual((plan['target_seconds'], plan['pacing_mode']), (240, 'natural'))
        before = len(self.fixture.requests)
        self.request(400, '/api/plan', self.plan_input(duration=241))
        self.assertEqual(len(self.fixture.requests), before)
        batch = self.request(201, '/api/batch', self.plan_input(count=2, pacing_mode='natural'))
        self.assertEqual(len(batch['jobs']), 2)
        for job in batch['jobs']:
            self.assertEqual(job['target_seconds'], 17)
            self.assertEqual(job['pacing_mode'], 'natural')
            self.assertEqual(job['model_source']['connection_id'], saved['id'])
            self.assertEqual(job['scenes'], ['Make one small idea clear.'])
            self.cancel(job)
        spec = {'script': 'Make one small idea clear.', 'target_seconds': 17,
                'model_source': dict(plan['model_source'], api_key='must-not-be-saved', base_url='must-not-be-saved')}
        job = self.request(201, '/api/projects', spec)
        self.assertNotIn('must-not-be-saved', json.dumps(job))
        self.cancel(job)
        self.assertEqual(self.request(200, '/api/billing')['reserved'], 0)

    def test_route_and_connection_revisions_do_not_silently_switch_models(self):
        saved = self.save(); self.select(saved)
        old = self.plan_input()
        changed = self.request(200, '/api/models/connections', {'id': saved['id'], 'expected_revision': saved['revision'], 'name': 'Edited model'})['connection']
        rejected = self.request(400, '/api/plan', old)
        self.assertIn(rejected['code'], ('connection_changed', 'route_changed'))
        self.assertEqual(self.fixture.requests, [])
        self.select(changed)
        self.request(200, '/api/plan', self.plan_input())
        self.action(changed, 'disable')
        self.request(400, '/api/plan', self.plan_input())
        self.assertEqual(len(self.fixture.requests), 1)

    def test_workspace_roles_apply_at_http_boundary(self):
        workspace = self.h.team(self.owner)
        editor = self.h.register('model-editor', verified=True)
        viewer = self.h.register('model-viewer', verified=True)
        self.h.join(self.owner, workspace, editor, 'editor')
        self.h.join(self.owner, workspace, viewer, 'viewer')
        saved = self.request(200, '/api/models/connections', dict(self.fixture.config(), name='Team model', api_key='team-private-key'), workspace=workspace)['connection']
        self.request(200, '/api/models/route', {'connection_id': saved['id'], 'connection_revision': 1, 'expected_revision': 0}, workspace=workspace)
        for user in (editor, viewer):
            listing = self.request(200, '/api/models/connections', user=user, workspace=workspace)
            self.assertNotIn('team-private-key', json.dumps(listing))
            self.request(403, '/api/models/connections', {'name': 'Forbidden'}, user=user, workspace=workspace)
            self.request(403, '/api/models/action', {'id': saved['id'], 'expected_revision': 1, 'action': 'bridge_token'}, user=user, workspace=workspace)
        payload = dict(provider='connection', topic='A useful idea', duration=17,
                       model_route_revision=1, model_connection_revision=1)
        self.request(403, '/api/plan', payload, user=viewer, workspace=workspace)
        self.request(200, '/api/plan', payload, user=editor, workspace=workspace)
        stranger = self.h.register('model-stranger', verified=True)
        self.assertEqual(self.request(200, '/api/models/connections', user=stranger)['connections'], [])
        self.request(400, '/api/models/action', {'id': saved['id'], 'expected_revision': 1, 'action': 'test'}, user=stranger)
        self.request(409, '/api/models/connections', {'name': 'Wrong workspace'}, user=stranger, workspace=workspace)

    def test_bad_provider_text_cannot_queue_or_expose_credential(self):
        saved = self.save(); self.select(saved)
        self.fixture.response = {'choices': [{'message': {'content': 'fixture-private-key'}}]}
        failed = self.action(saved, 'test')['connection']
        self.assertEqual(failed['test']['status'], 'failed')
        self.assertNotIn('fixture-private-key', json.dumps(failed))
        error = self.request(400, '/api/batch', self.plan_input(count=2))
        self.assertNotIn('fixture-private-key', json.dumps(error))
        self.assertEqual(self.request(200, '/api/projects'), [])
        self.assertEqual(self.request(200, '/api/billing')['reserved'], 0)

    def test_connection_edit_during_generation_discards_batch_without_reserving_credits(self):
        saved = self.save(); self.select(saved)
        payload = self.plan_input(count=2)
        self.fixture.gate = threading.Event()
        with concurrent.futures.ThreadPoolExecutor() as pool:
            pending = pool.submit(self.h.call, '/api/batch', payload, self.owner)
            deadline = time.monotonic()+4
            while not self.fixture.requests and time.monotonic()<deadline:
                time.sleep(.01)
            self.assertTrue(self.fixture.requests)
            self.request(200, '/api/models/connections', {'id': saved['id'], 'expected_revision': saved['revision'], 'model': 'new-model'})
            self.fixture.gate.set()
            status, result, _ = pending.result(5)
        self.assertEqual(status, 400, result)
        self.assertEqual(len(self.fixture.requests), 1)
        self.assertEqual(self.request(200, '/api/projects'), [])
        self.assertEqual(self.request(200, '/api/billing')['reserved'], 0)

    def test_strategy_agent_campaign_can_preserve_connected_model_source(self):
        saved = self.save(); self.select(saved)
        body = self.plan_input(start='2026-12-15', days=1, providers=['youtube'], language='en')
        strategy = self.request(200, '/api/strategy', body)
        self.assertEqual(strategy['source'], 'connection')
        self.assertEqual(strategy['items'][0]['model_source']['connection_id'], saved['id'])
        created = self.request(201, '/api/agent', body)
        self.assertEqual(len(created['ids']), 1)
        self.request(200, '/api/agent/action', {'id': created['ids'][0], 'action': 'render'})
        job = self.request(200, '/api/projects')[0]
        self.assertEqual(job['model_source']['connection_id'], saved['id'])
        self.cancel(job)
        campaign = self.request(201, '/api/campaign', dict(body, name='Connected planning', limit=1))
        self.request(200, '/api/campaign/action', {'id': campaign['id'], 'action': 'dispatch'})
        tasks = self.request(200, '/api/agent')
        self.assertTrue(all(t['plan']['model_source']['connection_id'] == saved['id'] for t in tasks))

    def test_legacy_agent_platform_field_stays_template_based(self):
        created = self.request(201, '/api/agent', {'topic': 'Creative ideas', 'start': '2026-12-15',
            'days': 1, 'providers': ['youtube'], 'provider': 'youtube', 'duration': 17})
        task = next(t for t in self.request(200, '/api/agent') if t['id'] == created['ids'][0])
        self.assertEqual(task['plan']['production']['provider'], 'template')
        self.assertEqual(task['plan']['provider'], 'youtube')
        self.assertEqual(self.fixture.requests, [])

    def test_bridge_worker_process_completes_a_real_gateway_job_and_can_be_revoked(self):
        saved = self.save(transport='bridge', api_key='', base_url='')
        issued = self.action(saved, 'bridge_token', expires_hours=1)
        saved, token = issued['connection'], issued['worker_token']
        self.select(saved)
        log = (self.h.state / 'gpu-worker.log').open('wb')
        environment = {'PATH': os.environ.get('PATH', '/usr/bin:/bin'), 'PYTHONUNBUFFERED': '1',
                       'STUDIO_GPU_TOKEN': token, 'LOCAL_MODEL_API_KEY': 'runtime-private-key'}
        worker = subprocess.Popen([sys.executable, 'scripts/gpu_bridge.py', '--studio-url', self.h.origin,
            '--local-base-url', self.fixture.origin+'/v1', '--model', 'fixture-model',
            '--adapter', 'openai', '--device', 'local protocol fixture; no GPU',
            '--session-seconds', '60', '--allow-http-localhost'], cwd=prior.ROOT,
            env=environment, stdin=subprocess.DEVNULL, stdout=log, stderr=log)
        def stop():
            if worker.poll() is None:
                worker.terminate()
                worker.wait(5)
            log.close()
        self.addCleanup(stop)
        deadline = time.monotonic()+6
        online = None
        while time.monotonic()<deadline:
            online = self.request(200, '/api/models/connections')['connections'][0]['bridge']
            if online['online']:
                break
            if worker.poll() is not None:
                self.fail('GPU protocol worker stopped before becoming available')
            time.sleep(.04)
        self.assertTrue(online['online'], online)
        plan = self.request(200, '/api/plan', self.plan_input())
        self.assertEqual(plan['model_source']['transport'], 'bridge')
        self.assertEqual(plan['scenes'][0]['narration'], 'Make one small idea clear.')
        self.assertEqual(self.fixture.requests[-1]['headers']['authorization'], 'Bearer runtime-private-key')
        self.assertNotIn(token, json.dumps(self.fixture.requests))
        with self.h.db() as c:
            self.assertEqual(c.execute("SELECT count(*) FROM model_bridge_jobs WHERE status='completed'").fetchone()[0], 1)
        self.action(saved, 'revoke_bridge')
        worker.wait(8)
        self.assertEqual(worker.returncode, 2)
        log.flush()
        log_text = (self.h.state/'gpu-worker.log').read_text()
        self.assertNotIn(token, log_text)
        self.assertNotIn('runtime-private-key', log_text)
        self.assertEqual(len(self.fixture.requests), 1)

    def test_bridge_routes_do_not_accept_browser_cookie_as_worker_authority(self):
        for endpoint in ('poll', 'heartbeat', 'complete'):
            self.request(403, '/api/model-bridge/'+endpoint, {'worker_id': 'test'})
            payload = {'worker_id': 'test', 'model': 'fixture-model', 'adapter': 'openai', 'device': 'fixture'}
            if endpoint == 'complete':
                payload = {'worker_id': 'test', 'job_id': 'a'*32, 'lease_token': 'b'*48,
                           'result': {'text': 'A harmless response.', 'model': 'fixture-model'}}
            self.h.expect(403, '/api/model-bridge/'+endpoint, payload,
                          headers={'Authorization': 'Bearer not-a-worker-token', 'Origin': 'https://wrong.example.test'})
            self.request(405, '/api/model-bridge/'+endpoint)
        self.h.expect(401, '/api/models/connections')
        self.request(403, '/api/models/connections', {'name': 'Bad origin'}, headers={'Origin': 'https://wrong.example.test'})

    def test_models_page_guides_and_source_only_kit_are_authenticated(self):
        self.assertIn(b'Model Connections', self.request(200, '/models'))
        capabilities = self.request(200, '/api/models/capabilities')
        self.assertEqual(capabilities['capabilities'], ['text_generation'])
        for path in ('/guides/local-models', '/guides/kaggle', '/guides/gpu-bn'):
            self.assertGreater(len(self.request(200, path)), 100)
        data = self.request(200, '/api/models/bridge-kit')
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            self.assertEqual(len(archive.namelist()), 7)
            self.assertTrue(any(name.endswith('scripts/gpu_bridge.py') for name in archive.namelist()))
            self.assertFalse(any('state/' in name or name.endswith('.key') for name in archive.namelist()))
        self.h.expect(401, '/api/models/bridge-kit')


if __name__ == '__main__':
    unittest.main()
