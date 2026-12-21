"""Durable bridge leases with real encrypted SQLite state and worker messages."""
import concurrent.futures
import contextlib
import hashlib
import json
import os
import time
import unittest

from cryptography.fernet import Fernet

import model_connections as models
import workspaces
from test_model_connections import MESSAGES, ModelFixture, STORY


class ModelBridgeQueueTests(ModelFixture):
    def setUp(self):
        super().setUp()
        created = self.save({'name': 'My GPU worker', 'transport': 'bridge', 'adapter': 'openai',
            'model': 'fixture-bridge-model', 'timeout_seconds': 10, 'max_output_tokens': 1024})
        issued = self.action(created, 'bridge_token')
        self.connection = issued['connection']
        self.token = issued['worker_token']
        self.select(self.connection)
        self.worker = {'worker_id': 'fixture-worker-1', 'adapter': 'openai',
                       'model': 'fixture-bridge-model', 'device': 'Local fixture CPU'}
        models.bridge_heartbeat(self.db, self.token, self.worker, root=self.root)

    def poll(self, **changes):
        return models.bridge_poll(self.db, self.token, {**self.worker, **changes}, root=self.root)

    def complete(self, leased, *, text='A useful complete answer.', error=None, **changes):
        body = {'worker_id': self.worker['worker_id'], 'job_id': leased['id'],
                'lease_token': leased['lease_token']}
        body.update({'error': error} if error is not None else {'result': {'text': text, 'model': self.worker['model']}})
        body.update(changes)
        return models.bridge_complete(self.db, self.token, body, root=self.root)

    def stored(self, identifier):
        with self.db() as c:
            row = c.execute('SELECT ' + ','.join(models.JOB_COLUMNS) + ' FROM model_bridge_jobs WHERE id=?', (identifier,)).fetchone()
        return dict(zip(models.JOB_COLUMNS, row))

    @contextlib.contextmanager
    def running(self, role='editor', messages=None, function=None):
        generate = function or self.bound(role)[0]
        pool = concurrent.futures.ThreadPoolExecutor(max_workers=1)
        future = pool.submit(generate, MESSAGES if messages is None else messages)
        try:
            deadline = time.monotonic() + 4
            identifier = None
            while time.monotonic() < deadline:
                with self.db() as c:
                    row = c.execute("SELECT id FROM model_bridge_jobs WHERE status='queued' ORDER BY created DESC LIMIT 1").fetchone()
                if row:
                    identifier = row[0]
                    break
                if future.done():
                    future.result()
                    self.fail('Expected a queued bridge request')
                time.sleep(.01)
            self.assertIsNotNone(identifier, 'Bridge request was not queued within its local test budget')
            yield future, identifier
        finally:
            with self.db() as c:
                c.execute("UPDATE model_bridge_jobs SET deadline=0 WHERE status IN ('queued','running')")
            try:
                future.result(timeout=4)
            except Exception:
                pass
            pool.shutdown(wait=True)

    def test_token_is_hashed_time_limited_and_only_returned_on_issuance(self):
        with self.db() as c:
            row = c.execute('SELECT bridge_token_hash,bridge_token_expires,secret FROM model_connections WHERE id=?',
                            (self.connection['id'],)).fetchone()
        self.assertEqual(row[0], hashlib.sha256(self.token.encode()).hexdigest())
        self.assertNotEqual(row[0], self.token)
        self.assertTrue(23 * 3600 < row[1] - time.time() <= 24 * 3600)
        self.assertFalse(row[2])
        for record in (self.list_models(), self.route(), self.poll()):
            self.assertNotIn(self.token, json.dumps(record))
            self.assertNotIn('bridge_token_hash', json.dumps(record))
        for value in (0, 169, True, 1.0, '24', None):
            with self.subTest(value=value), self.assertRaises(models.ModelConnectionError):
                self.action(self.connection, 'bridge_token', expires_hours=value)
        rotated = self.action(self.connection, 'bridge_token', expires_hours=168)
        self.assertNotEqual(rotated['worker_token'], self.token)
        with self.assertRaises(models.ModelConnectionError) as caught:
            self.poll()
        self.assertEqual(caught.exception.status, 403)

    def test_happy_path_encrypts_prompts_and_results_and_accepts_exact_completion_replay(self):
        with self.running() as (future, identifier):
            before = self.stored(identifier)
            self.assertNotIn(b'A private planning topic.', bytes(before['request']))
            envelope = json.loads(Fernet(os.environ['MODEL_CONNECTION_KEY'].encode()).decrypt(bytes(before['request'])))
            self.assertEqual((envelope['workspace'], envelope['connection'], envelope['job']),
                             (self.wid, self.connection['id'], identifier))
            leased = self.poll()['job']
            self.assertEqual(leased['messages'], MESSAGES)
            self.assertEqual(leased['model'], self.worker['model'])
            self.assertLessEqual(leased['max_output_tokens'], 1024)
            self.assertEqual(set(leased), {'id', 'lease_token', 'deadline', 'lease_seconds', 'model',
                                          'messages', 'max_output_tokens', 'json_mode', 'token_parameter'})
            self.assertNotIn(self.token, json.dumps(leased))
            self.assertEqual(self.complete(leased), {'ok': True})
            self.assertEqual(self.complete(leased), {'ok': True})
            self.assertEqual(future.result(timeout=4), 'A useful complete answer.')
            after = self.stored(identifier)
            self.assertEqual(after['status'], 'completed')
            self.assertEqual((bytes(after['request']), bytes(after['result'])), (b'', b''))
            self.assertTrue(after['completion_hash'])
            with self.assertRaises(models.ModelConnectionError):
                self.complete(leased, text='A different result must not overwrite it.')
        self.transport.assert_not_called()

    def test_poll_recovery_returns_same_live_lease_without_second_job_or_inference(self):
        with self.running() as (future, identifier):
            first = self.poll()['job']
            again = self.poll()['job']
            self.assertEqual((first['id'], first['lease_token']), (again['id'], again['lease_token']))
            self.assertEqual(first['deadline'], again['deadline'])
            heartbeat = models.bridge_heartbeat(self.db, self.token,
                {**self.worker, 'job_id': identifier, 'lease_token': first['lease_token']}, root=self.root)
            self.assertEqual(heartbeat['deadline'], first['deadline'])
            with self.assertRaises(models.ModelConnectionError):
                self.poll(worker_id='another-process')
            self.complete(first)
            self.assertEqual(future.result(timeout=4), 'A useful complete answer.')
        with self.db() as c:
            self.assertEqual(c.execute('SELECT count(*) FROM model_bridge_jobs').fetchone()[0], 1)

    def test_lease_expiry_is_terminal_and_never_returns_expired_job_again(self):
        with self.running() as (future, identifier):
            leased = self.poll()['job']
            with self.db() as c:
                c.execute('UPDATE model_bridge_jobs SET lease_until=? WHERE id=?', (time.time() - 1, identifier))
            self.assertIsNone(self.poll()['job'])
            with self.assertRaises(models.ModelConnectionError) as caught:
                future.result(timeout=4)
            self.assertEqual(caught.exception.code, 'bridge_lease_lost')
            with self.assertRaises(models.ModelConnectionError):
                self.complete(leased)
            stored = self.stored(identifier)
            self.assertEqual((stored['status'], bytes(stored['request']), bytes(stored['result'])), ('failed', b'', b''))
            self.assertFalse(stored['completion_hash'])

    def test_deadline_expiry_and_worker_error_are_safe_terminal_failures(self):
        with self.running() as (future, identifier):
            leased = self.poll()['job']
            with self.db() as c:
                c.execute('UPDATE model_bridge_jobs SET deadline=? WHERE id=?', (time.time() - 1, identifier))
            with self.assertRaises(models.ModelConnectionError):
                self.complete(leased)
            with self.assertRaises(models.ModelConnectionError) as caught:
                future.result(timeout=4)
            self.assertEqual(caught.exception.code, 'bridge_timeout')
        with self.running() as (future, identifier):
            leased = self.poll()['job']
            self.assertEqual(self.complete(leased, error='inference_timeout'), {'ok': True})
            self.assertEqual(self.complete(leased, error='inference_timeout'), {'ok': True})
            with self.assertRaises(models.ModelConnectionError):
                self.complete(leased, error='inference_failed')
            with self.assertRaises(models.ModelConnectionError) as caught:
                future.result(timeout=4)
            self.assertEqual(caught.exception.code, 'inference_timeout')
            self.assertTrue(self.stored(identifier)['completion_hash'])

    def test_role_removal_and_session_revocation_fence_claims_and_completed_results(self):
        with self.running() as (future, identifier):
            workspaces.update_member(self.db, self.owner, self.wid, self.users['editor'])
            self.assertIsNone(self.poll()['job'])
            with self.assertRaises(PermissionError):
                future.result(timeout=4)
            self.assertEqual(self.stored(identifier)['status'], 'failed')
        with self.running(role='owner') as (future, identifier):
            leased = self.poll()['job']
            with self.db() as c:
                c.execute('DELETE FROM sessions WHERE token=?', (self.sessions['owner'],))
            with self.assertRaises(models.ModelConnectionError):
                self.complete(leased)
            with self.assertRaises(PermissionError):
                future.result(timeout=4)
            self.assertEqual(self.stored(identifier)['status'], 'failed')

    def test_route_change_and_disable_stop_pending_waits_and_late_completion(self):
        with self.running() as (future, identifier):
            leased = self.poll()['job']
            current = self.route()
            models.set_route(self.db, self.owner, self.wid,
                {'connection_id': None, 'expected_revision': current['revision']}, session_hash=self.sessions['owner'])
            with self.assertRaises(models.ModelConnectionError):
                self.complete(leased)
            with self.assertRaises(models.ModelConnectionError):
                future.result(timeout=4)
            self.assertEqual(self.stored(identifier)['status'], 'failed')
        self.select(self.connection)
        with self.running() as (future, identifier):
            leased = self.poll()['job']
            self.action(self.connection, 'disable')
            with self.assertRaises(models.ModelConnectionError) as caught:
                self.complete(leased)
            self.assertEqual(caught.exception.status, 403)
            with self.assertRaises(models.ModelConnectionError):
                future.result(timeout=4)
            self.assertEqual(self.stored(identifier)['status'], 'failed')

    def test_token_rotation_expiry_and_config_edits_invalidate_old_worker_authority(self):
        with self.running() as (future, identifier):
            leased = self.poll()['job']
            rotated = self.action(self.connection, 'bridge_token', expires_hours=1)
            with self.assertRaises(models.ModelConnectionError):
                self.complete(leased)
            with self.assertRaises(models.ModelConnectionError):
                future.result(timeout=4)
            self.assertEqual(self.stored(identifier)['status'], 'failed')
        self.connection, self.token = rotated['connection'], rotated['worker_token']
        models.bridge_heartbeat(self.db, self.token, self.worker, root=self.root)
        with self.db() as c:
            c.execute('UPDATE model_connections SET bridge_token_expires=? WHERE id=?',
                      (int(time.time()) - 1, self.connection['id']))
        with self.assertRaises(models.ModelConnectionError):
            self.poll()
        saved = self.save({'id': self.connection['id'], 'expected_revision': self.connection['revision'], 'name': 'Updated worker'})
        self.assertFalse(saved['bridge']['token_set'])
        self.assertFalse(saved['bridge']['online'])

    def test_worker_mismatch_wrong_connection_and_secret_echo_never_complete_a_job(self):
        for update in ({'model': 'other'}, {'adapter': 'ollama'}, {'device': 'bad\nname'}, {'worker_id': 'bad/id'}):
            with self.subTest(update=update), self.assertRaises(models.ModelConnectionError):
                self.poll(**update)
        another = self.save({'name': 'Different GPU', 'transport': 'bridge', 'adapter': 'openai', 'model': 'fixture-bridge-model'})
        other_token = self.action(another, 'bridge_token')['worker_token']
        with self.running() as (future, identifier):
            leased = self.poll()['job']
            body = {'worker_id': self.worker['worker_id'], 'job_id': identifier, 'lease_token': leased['lease_token'],
                    'result': {'text': 'Useful answer.', 'model': self.worker['model']}}
            with self.assertRaises(models.ModelConnectionError):
                models.bridge_complete(self.db, other_token, body, root=self.root)
            for changes in ({'lease_token': 'a' * 48}, {'lease_token': 'é'},
                            {'worker_id': 'other-worker'}, {'result': {'text': 'answer', 'model': 'wrong-model'}}):
                with self.subTest(changes=changes), self.assertRaises(models.ModelConnectionError):
                    models.bridge_complete(self.db, self.token, {**body, **changes}, root=self.root)
            with self.assertRaises(models.ModelConnectionError) as caught:
                self.complete(leased, text='Do not expose ' + self.token)
            self.assertEqual(caught.exception.code, 'secret_echo')
            with self.assertRaises(models.ModelConnectionError):
                self.complete(leased, error='Raw error containing credentials')
            self.complete(leased)
            self.assertEqual(future.result(timeout=4), 'A useful complete answer.')

    def test_bridge_payload_envelope_binding_rejects_swapped_job_identity(self):
        with self.running() as (future, identifier):
            with self.db() as c:
                raw = c.execute('SELECT request FROM model_bridge_jobs WHERE id=?', (identifier,)).fetchone()[0]
                cipher = Fernet(os.environ['MODEL_CONNECTION_KEY'].encode())
                envelope = json.loads(cipher.decrypt(bytes(raw)))
                envelope['job'] = 'f' * 32
                c.execute('UPDATE model_bridge_jobs SET request=? WHERE id=?',
                          (cipher.encrypt(json.dumps(envelope).encode()), identifier))
            self.assertIsNone(self.poll()['job'])
            with self.assertRaises(models.ModelConnectionError):
                future.result(timeout=4)
            self.assertEqual(self.stored(identifier)['status'], 'failed')

    def test_offline_worker_is_visible_and_does_not_queue_unbounded_work(self):
        with self.db() as c:
            c.execute('UPDATE model_connections SET last_seen=0 WHERE id=?', (self.connection['id'],))
        self.assertFalse(self.list_models()[0]['bridge']['online'])
        with self.assertRaises(models.ModelConnectionError) as caught:
            self.bound()[0](MESSAGES)
        self.assertEqual(caught.exception.code, 'bridge_offline')
        with self.db() as c:
            self.assertEqual(c.execute('SELECT count(*) FROM model_bridge_jobs').fetchone()[0], 0)

    def test_director_test_can_use_unrouted_bridge_and_records_only_valid_storyboard_evidence(self):
        current = self.route()
        models.set_route(self.db, self.owner, self.wid,
            {'connection_id': None, 'expected_revision': current['revision']}, session_hash=self.sessions['owner'])
        def test_connection(_):
            return self.action(self.connection, 'test')
        with self.running(role='owner', function=test_connection) as (future, identifier):
            leased = self.poll()['job']
            self.assertIsNone(self.stored(identifier)['route_revision'])
            self.complete(leased, text=STORY)
            result = future.result(timeout=4)
            self.assertEqual(result['connection']['test']['status'], 'passed')
            self.assertIsNone(self.route()['connection_id'])
        with self.assertRaises(models.ModelConnectionError):
            self.action(self.connection, 'discover')


if __name__ == '__main__':
    unittest.main()
