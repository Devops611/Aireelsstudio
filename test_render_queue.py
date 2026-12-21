"""State-machine and accounting tests; rendering media is smoke-tested separately."""
import concurrent.futures
import os
import tempfile
import threading
import time
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

import billing
import database
import render_queue as queue


class RenderQueueTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.db = lambda: database.connect(self.root/'db.sqlite')
        self.env = patch.dict(os.environ, {'BILLING_MODE': 'sandbox', 'DATABASE_URL': '',
                                         'RENDER_MAX_ATTEMPTS': '3', 'RENDER_LEASE_SECONDS': '60'})
        self.env.start()
        self.addCleanup(self.env.stop)
        database.configure(self.db)
        billing.init(self.db)
        queue.init(self.db)
        self.uid = uuid.uuid4().hex
        billing.ensure_account(self.db, self.uid)

    def project(self, **updates):
        return dict(id=uuid.uuid4().hex, title='A test render', scenes=['First scene'],
                    storyboard=[], style='cinematic', **updates)

    def enqueue(self, project=None, key=None, uid=None):
        with self.db() as c:
            c.execute('BEGIN IMMEDIATE')
            return queue.enqueue(c, uid or self.uid, project or self.project(), key)

    def account(self):
        return billing.account(self.db, self.uid)

    def test_idempotent_creation_and_user_scoping(self):
        first = self.enqueue(key='render-1')
        again = self.enqueue(key='render-1')
        self.assertEqual(first['id'], again['id'])
        self.assertEqual(len(queue.list_jobs(self.db, self.uid)), 1)
        self.assertEqual(self.account()['reserved'], 1)
        changed = self.project()
        changed['title'] = 'Different title'
        with self.assertRaisesRegex(ValueError, 'Idempotency'):
            self.enqueue(changed, 'render-1')
        other = uuid.uuid4().hex
        self.assertEqual(queue.list_jobs(self.db, other), [])
        self.assertIsNone(queue.get_job(self.db, other, first['id']))
        with self.assertRaises(ValueError):
            queue.cancel(self.db, other, first['id'])
        distinct = self.enqueue(key='render-1', uid=other)
        self.assertNotEqual(first['id'], distinct['id'])
        self.assertEqual(self.account()['reserved'], 1)

    def test_atomic_batch_insufficient_credits_rolls_back(self):
        with self.assertRaisesRegex(ValueError, 'Insufficient'):
            with self.db() as c:
                c.execute('BEGIN IMMEDIATE')
                for _ in range(2):
                    p = self.project()
                    p['scenes'] = ['A scene']*20
                    queue.enqueue(c, self.uid, p)
        self.assertEqual(queue.list_jobs(self.db, self.uid), [])
        self.assertEqual(self.account()['available'], 30)
        self.assertEqual(self.account()['reserved'], 0)

    def test_active_quota_serialized_and_replay_allowed(self):
        first = self.enqueue(key='once')
        second = self.enqueue()
        with self.assertRaisesRegex(ValueError, 'limit'):
            self.enqueue()
        self.assertEqual(self.enqueue(key='once')['id'], first['id'])
        queue.cancel(self.db, self.uid, second['id'])
        self.enqueue()
        with self.assertRaisesRegex(ValueError, 'limit'):
            queue.retry(self.db, self.uid, second['id'])
        self.assertEqual(self.account()['reserved'], 2)

    def test_simultaneous_claims_are_unique(self):
        billing.sandbox_switch(self.db, self.uid, 'agency')
        for _ in range(10):
            self.enqueue()
        barrier = threading.Barrier(8)
        def take(i):
            barrier.wait()
            return queue.claim(self.db, 'worker-'+str(i))
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            jobs = list(pool.map(take, range(8)))
        self.assertEqual(len({j['id'] for j in jobs}), 8)
        self.assertTrue(all(j['attempts'] == 1 for j in jobs))
        self.assertEqual(queue.summary(self.db)['counts']['rendering'], 8)
        self.assertEqual(queue.summary(self.db)['counts']['queued'], 2)

    def test_expired_lease_recovers_and_fences_old_worker(self):
        p = self.enqueue()
        first = queue.claim(self.db, 'old', lease_seconds=10, now=100)
        second = queue.claim(self.db, 'new', lease_seconds=10, now=110)
        self.assertEqual(second['id'], p['id'])
        self.assertEqual(second['attempts'], 2)
        self.assertNotEqual(first['lease_token'], second['lease_token'])
        self.assertFalse(queue.heartbeat(self.db, p['id'], first['lease_token'], now=111))
        self.assertFalse(queue.complete(self.db, p['id'], first['lease_token'], {}, self.root, now=111))
        self.assertFalse(queue.fail(self.db, p['id'], first['lease_token'], 'late failure', now=111))
        self.assertTrue(queue.heartbeat(self.db, p['id'], second['lease_token'], 25, now=111))
        self.assertEqual(self.account()['reserved'], 1)
        self.assertEqual(self.account()['used'], 0)

    def test_lease_exhaustion_releases_reservation(self):
        with patch.dict(os.environ, {'RENDER_MAX_ATTEMPTS': '1'}):
            p = self.enqueue()
        queue.claim(self.db, 'lost', lease_seconds=10, now=100)
        self.assertIsNone(queue.claim(self.db, 'replacement', lease_seconds=10, now=110))
        self.assertEqual(queue.get_job(self.db, self.uid, p['id'])['status'], 'failed')
        self.assertEqual(self.account()['available'], 30)
        self.assertEqual(self.account()['reserved'], 0)
        self.assertEqual(queue.recover(self.db, now=111), 0)
        self.assertEqual(self.account()['available'], 30)

    def test_cancel_running_invalidates_lease_and_retry_reserves_fresh(self):
        p = self.enqueue()
        running = queue.claim(self.db, 'worker')
        cancelled = queue.cancel(self.db, self.uid, p['id'])
        self.assertEqual(cancelled['status'], 'cancelled')
        self.assertEqual(queue.cancel(self.db, self.uid, p['id'])['status'], 'cancelled')
        self.assertFalse(queue.heartbeat(self.db, p['id'], running['lease_token']))
        self.assertEqual(self.account()['available'], 30)
        retried = queue.retry(self.db, self.uid, p['id'])
        self.assertEqual(retried['status'], 'queued')
        fresh = queue.claim(self.db, 'worker2')
        self.assertNotEqual(fresh['bill_key'], running['bill_key'])
        self.assertEqual(fresh['attempts'], 1)
        self.assertEqual(self.account()['reserved'], 1)

    def test_completion_promotes_only_fenced_output_and_charges_once(self):
        p = self.enqueue()
        job = queue.claim(self.db, 'worker')
        directory = queue.attempt_directory(self.root, self.uid, p['id'], job['lease_token'])
        directory.mkdir(parents=True)
        for name in queue.ASSETS:
            (directory/name).write_bytes(b'fixture-'+name.encode())
        result = dict(attempt_dir=str(directory), actual_durations=[2.5],
                      duration=2.5, output_resolution='1080x1920')
        self.assertTrue(queue.complete(self.db, p['id'], job['lease_token'], result, self.root))
        self.assertFalse(queue.complete(self.db, p['id'], job['lease_token'], result, self.root))
        public = queue.get_job(self.db, self.uid, p['id'])
        self.assertEqual(public['status'], 'ready')
        self.assertEqual(public['progress'], 100)
        self.assertEqual(public['actual_durations'], [2.5])
        self.assertNotIn('attempt_dir', public)
        self.assertEqual((directory.parent/'video.mp4').read_bytes(), b'fixture-video.mp4')
        self.assertEqual(self.account()['used'], 1)
        self.assertEqual(self.account()['balance'], 29)
        self.assertEqual(self.account()['reserved'], 0)
        with self.assertRaises(ValueError):
            queue.retry(self.db, self.uid, p['id'])

    def test_missing_output_does_not_charge_and_failure_releases(self):
        p = self.enqueue()
        job = queue.claim(self.db, 'worker')
        directory = queue.attempt_directory(self.root, self.uid, p['id'], job['lease_token'])
        directory.mkdir(parents=True)
        with self.assertRaisesRegex(ValueError, 'missing'):
            queue.complete(self.db, p['id'], job['lease_token'], {'attempt_dir': str(directory)}, self.root)
        self.assertEqual(self.account()['used'], 0)
        self.assertEqual(self.account()['reserved'], 1)
        self.assertTrue(queue.fail(self.db, p['id'], job['lease_token'], 'Missing output'))
        self.assertFalse(queue.fail(self.db, p['id'], job['lease_token'], 'duplicate'))
        self.assertEqual(self.account()['available'], 30)

    def test_quote_and_progress_bounds(self):
        p = self.project()
        p['scenes'] = ['First', 'Second', 'Third']
        p['storyboard'] = [{'visual': 'cube3d'}, {'visual': 'grid'}, {'visual': 'torus3d'}]
        self.assertEqual(queue.credit_cost(p), 5)
        self.enqueue(p)
        job = queue.claim(self.db, 'worker')
        self.assertTrue(queue.heartbeat(self.db, job['id'], job['lease_token'], 80))
        self.assertTrue(queue.heartbeat(self.db, job['id'], job['lease_token'], 50))
        self.assertEqual(queue.get_job(self.db, self.uid, job['id'])['progress'], 80)
        with self.assertRaises(ValueError):
            queue.heartbeat(self.db, job['id'], job['lease_token'], 100)
        self.assertEqual(self.account()['reserved'], 5)


if __name__ == '__main__':
    unittest.main()
