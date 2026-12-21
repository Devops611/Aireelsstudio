"""One owner's team and personal workspaces share credits and render capacity."""
import concurrent.futures
import uuid
import unittest

import billing
import render_queue as queue
import workspaces
from test_workspaces import WorkspaceFixture


class WorkspaceBillingTests(WorkspaceFixture):
    def setUp(self):
        super().setUp()
        queue.init(self.db)
        self.team2 = workspaces.create(self.db, self.owner, 'Second team')
        self.wid2 = self.team2['id']

    def project(self, scenes=1):
        return dict(id=uuid.uuid4().hex, title='Shared-owner render', scenes=['Scene'] * scenes,
                    storyboard=[], style='cinematic')

    def enqueue(self, wid, scenes=1, key=None, factory=None):
        with (factory or self.db)() as c:
            c.execute('BEGIN IMMEDIATE')
            return queue.enqueue(c, wid, self.project(scenes), key)

    def snapshot(self, uid=None):
        result = billing.account(self.db, uid or self.owner)
        return result['balance'], result['reserved'], result['available'], result['used']

    def test_creation_does_not_mint_credits_and_bindings_are_immutable(self):
        with self.db() as c:
            self.assertEqual(c.execute('SELECT count(*) FROM billing_accounts').fetchone()[0], 0)
            self.assertEqual(billing.workspace_owner(c, self.wid), self.owner)
            self.assertEqual(billing.workspace_owner(c, self.owner), self.owner)
            self.assertEqual(billing.workspace_owner(c, 'legacy'), 'legacy')
            self.assertEqual(billing.bind_workspace(c, self.wid, self.owner), self.owner)
        with self.assertRaisesRegex(ValueError, 'cannot be changed'):
            with self.db() as c:
                c.execute('BEGIN IMMEDIATE')
                billing.bind_workspace(c, self.wid, self.users['other'])
        self.enqueue(self.wid)
        self.assertEqual(self.snapshot(), (30, 1, 29, 0))
        with self.db() as c:
            self.assertEqual(c.execute('SELECT uid FROM billing_accounts').fetchall(), [(self.owner,)])
            self.assertEqual(c.execute("SELECT count(*) FROM credit_ledger WHERE kind='grant'").fetchone()[0], 1)
            self.assertEqual(billing.workspace_owner(c, self.wid), self.owner)

    def test_personal_and_teams_share_capacity_without_sharing_job_visibility(self):
        one = self.enqueue(self.owner)
        two = self.enqueue(self.wid)
        for wid in (self.owner, self.wid, self.wid2):
            with self.assertRaisesRegex(ValueError, 'Active render limit'):
                self.enqueue(wid)
        self.assertEqual(self.snapshot(), (30, 2, 28, 0))
        self.assertEqual([j['id'] for j in queue.list_jobs(self.db, self.owner)], [one['id']])
        self.assertEqual([j['id'] for j in queue.list_jobs(self.db, self.wid)], [two['id']])
        self.assertEqual(queue.list_jobs(self.db, self.wid2), [])
        self.assertIsNone(queue.get_job(self.db, self.wid2, one['id']))
        with self.assertRaises(ValueError):
            queue.cancel(self.db, self.wid2, one['id'])
        queue.cancel(self.db, self.owner, one['id'])
        self.enqueue(self.wid2)
        self.assertEqual(self.snapshot(), (30, 2, 28, 0))

    def test_other_owners_have_independent_capacity_and_balance(self):
        self.enqueue(self.owner); self.enqueue(self.wid)
        other = workspaces.create(self.db, self.users['other'], 'Independent owner')
        self.enqueue(other['id']); self.enqueue(self.users['other'])
        self.assertEqual(self.snapshot(), (30, 2, 28, 0))
        self.assertEqual(self.snapshot(self.users['other']), (30, 2, 28, 0))
        with self.db() as c:
            self.assertEqual(c.execute('SELECT count(*) FROM billing_accounts').fetchone()[0], 2)

    def test_insufficient_shared_balance_rolls_back_job_and_no_team_grant(self):
        self.enqueue(self.wid, scenes=20)
        with self.assertRaisesRegex(ValueError, 'Insufficient credits'):
            self.enqueue(self.wid2, scenes=15)
        self.assertEqual(self.snapshot(), (30, 20, 10, 0))
        self.assertEqual(queue.list_jobs(self.db, self.wid2), [])
        with self.db() as c:
            self.assertEqual(c.execute('SELECT count(*) FROM billing_accounts').fetchone()[0], 1)
            self.assertEqual(c.execute('SELECT count(*) FROM credit_reservations').fetchone()[0], 1)

    def test_cancel_retry_failure_and_completion_use_owner_reservation(self):
        job = self.enqueue(self.wid, scenes=3)
        queue.cancel(self.db, self.wid, job['id'])
        self.assertEqual(self.snapshot(), (30, 0, 30, 0))
        queue.retry(self.db, self.wid, job['id'])
        claimed = queue.claim(self.db, 'worker-fail')
        self.assertEqual(claimed['uid'], self.wid)
        self.assertTrue(queue.fail(self.db, job['id'], claimed['lease_token'], 'Fixture failure'))
        self.assertEqual(self.snapshot(), (30, 0, 30, 0))
        queue.retry(self.db, self.wid, job['id'])
        claimed = queue.claim(self.db, 'worker-finish')
        directory = queue.attempt_directory(self.root, self.wid, job['id'], claimed['lease_token'])
        directory.mkdir(parents=True)
        for name in queue.ASSETS:
            (directory / name).write_bytes(b'synthetic-output')
        self.assertTrue(queue.complete(self.db, job['id'], claimed['lease_token'],
                                      {'attempt_dir': str(directory), 'duration': 3}, self.root))
        self.assertFalse(queue.complete(self.db, job['id'], claimed['lease_token'], {}, self.root))
        self.assertEqual(self.snapshot(), (27, 0, 27, 3))
        self.assertEqual(queue.get_job(self.db, self.wid, job['id'])['status'], 'ready')
        with self.db() as c:
            self.assertEqual(c.execute('SELECT DISTINCT uid FROM credit_reservations').fetchall(), [(self.owner,)])
            self.assertEqual(c.execute('SELECT DISTINCT uid FROM credit_ledger').fetchall(), [(self.owner,)])
            self.assertIsNone(c.execute('SELECT 1 FROM billing_accounts WHERE uid=?', (self.wid,)).fetchone())

    def test_retry_obeys_aggregate_owner_quota(self):
        cancelled = self.enqueue(self.wid)
        queue.cancel(self.db, self.wid, cancelled['id'])
        self.enqueue(self.owner); self.enqueue(self.wid2)
        with self.assertRaisesRegex(ValueError, 'Active render limit'):
            queue.retry(self.db, self.wid, cancelled['id'])
        self.assertEqual(self.snapshot(), (30, 2, 28, 0))
        self.assertEqual(queue.get_job(self.db, self.wid, cancelled['id'])['status'], 'cancelled')

    def test_owner_plan_applies_to_all_workspaces_and_idempotency_is_scoped(self):
        billing.sandbox_switch(self.db, self.owner, 'creator')
        first = self.enqueue(self.wid, key='same-key')
        replay = self.enqueue(self.wid, key='same-key')
        other_scope = self.enqueue(self.wid2, key='same-key')
        self.assertEqual(first['id'], replay['id'])
        self.assertNotEqual(first['id'], other_scope['id'])
        self.enqueue(self.owner); self.enqueue(self.wid2)
        with self.assertRaisesRegex(ValueError, 'Active render limit'):
            self.enqueue(self.wid)
        self.assertEqual(self.enqueue(self.wid, key='same-key')['id'], first['id'])
        self.assertEqual(self.snapshot(), (330, 4, 326, 0))

    def test_concurrent_personal_and_team_submissions_never_exceed_shared_quota(self):
        scopes = (self.owner, self.wid, self.wid2)
        def attempt(i):
            try:
                self.enqueue(scopes[i % len(scopes)])
                return True
            except ValueError as exc:
                self.assertIn('Active render limit', str(exc))
                return False
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
            results = list(pool.map(attempt, range(12)))
        self.assertEqual(sum(results), 2)
        self.assertEqual(self.snapshot(), (30, 2, 28, 0))
        with self.db() as c:
            self.assertEqual(c.execute('SELECT count(*) FROM render_jobs').fetchone()[0], 2)
            self.assertEqual(c.execute('SELECT count(*) FROM billing_accounts').fetchone()[0], 1)

    def test_editor_spends_workspace_owner_credit_and_revocation_stops_next_submit(self):
        self.join('editor')
        uid = self.users['editor']; session = self.sessions['editor']
        workspaces.switch(self.db, uid, session, self.wid)
        factory = workspaces.scoped_db(self.db, uid, self.wid, 'content.write', session)
        self.enqueue(self.wid, factory=factory)
        self.assertEqual(self.snapshot(), (30, 1, 29, 0))
        with self.db() as c:
            self.assertIsNone(c.execute('SELECT 1 FROM billing_accounts WHERE uid=?', (uid,)).fetchone())
        workspaces.update_member(self.db, self.owner, self.wid, uid)
        with self.assertRaises(PermissionError):
            self.enqueue(self.wid, factory=factory)
        self.assertEqual(self.snapshot(), (30, 1, 29, 0))
        self.assertEqual(len(queue.list_jobs(self.db, self.wid)), 1)


if __name__ == '__main__':
    unittest.main()
