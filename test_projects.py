"""Project service regressions across account scope, quotas and v1.8 migration."""
import json
import os
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

import billing
import database
import projects
import render_queue


class ProjectServiceTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.env = patch.dict(os.environ, {'DATABASE_URL': '', 'BILLING_MODE': 'sandbox',
                                         'MAX_TIMELINE_SECONDS': '300', 'OPENAI_API_KEY': '',
                                         'OPENAI_MODEL': ''})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.db = lambda: database.connect(self.root/'accounts.sqlite')
        database.configure(self.db)
        billing.init(self.db)
        render_queue.init(self.db)
        self.uid, self.other = uuid.uuid4().hex, uuid.uuid4().hex
        billing.ensure_account(self.db, self.uid)

    def input(self, **updates):
        x = {'title': 'A scoped project', 'script': 'One scene.', 'style': 'minimal'}
        x.update(updates)
        return x

    def account(self):
        return billing.account(self.db, self.uid)

    def test_batch_quota_failure_creates_no_jobs_or_holds(self):
        with self.assertRaisesRegex(ValueError, 'limit'):
            projects.submit_batch(self.db, self.root, self.uid,
                                  {'topic': 'Small creative experiments', 'count': 3, 'duration': 15})
        self.assertEqual(render_queue.list_jobs(self.db, self.uid), [])
        self.assertEqual(self.account()['available'], 30)
        self.assertEqual(self.account()['reserved'], 0)
        with self.db() as c:
            self.assertEqual(c.execute('SELECT count(*) FROM credit_reservations').fetchone()[0], 0)

    def test_batch_validation_failure_happens_before_reservations(self):
        drafts = [self.input(), self.input(script='x'*301)]
        with patch('automation.batch', return_value=drafts):
            with self.assertRaisesRegex(ValueError, '300'):
                projects.submit_batch(self.db, self.root, self.uid, {})
        self.assertEqual(render_queue.list_jobs(self.db, self.uid), [])
        self.assertEqual(self.account()['reserved'], 0)

    def test_batch_succeeds_with_shared_batch_id_and_exact_quote(self):
        result = projects.submit_batch(self.db, self.root, self.uid,
                                       {'topic': 'Creative ideas', 'count': 2, 'duration': 15})
        jobs = result['jobs']
        self.assertEqual(len(jobs), 2)
        self.assertTrue(all(p['batch_id'] == result['batch_id'] for p in jobs))
        self.assertEqual(self.account()['reserved'], sum(p['credit_cost'] for p in jobs))
        self.assertEqual(self.account()['used'], 0)
        self.assertEqual(projects.listing(self.db, self.root, self.other), [])

    def test_reference_style_is_owned_and_snapshot_validated(self):
        sid = uuid.uuid4().hex
        preset = dict(id=sid, name='Owner palette', background='101124', foreground='A78BFA',
                      transition='fade', visual='grid', motion_rate=1.2)
        folder = projects.workspace(self.root, self.uid)/'styles'
        folder.mkdir()
        path = folder/(sid+'.json')
        path.write_text(json.dumps(preset))
        quoted = projects.quote(self.root, self.uid, self.input(reference_style=sid))
        self.assertEqual(quoted['credits'], 1)
        with self.assertRaisesRegex(ValueError, 'account'):
            projects.validate(self.root, self.other, self.input(reference_style=sid))
        submitted = projects.submit(self.db, self.root, self.uid, self.input(reference_style=sid))
        preset['foreground'] = 'FFFFFF'
        path.write_text(json.dumps(preset))
        self.assertEqual(render_queue.get_job(self.db, self.uid, submitted['id'])['reference_style']['foreground'], 'A78BFA')
        preset['background'] = 'red,drawtext=bad'
        path.write_text(json.dumps(preset))
        with self.assertRaisesRegex(ValueError, 'palette'):
            projects.validate(self.root, self.uid, self.input(reference_style=sid))

    def test_validation_rejects_unsafe_or_unbounded_inputs(self):
        cases = [self.input(script='x '*6001), self.input(reference_style='../private'),
                 self.input(speed=True), self.input(speed=31), self.input(music='true'),
                 self.input(storyboard=[{'visual': 'unsupported'}]),
                 self.input(music_volume=float('inf')),
                 self.input(script='\n'.join(['Scene']*6), storyboard=[{'duration': 60}]*6)]
        for x in cases:
            with self.subTest(x=x), self.assertRaises(ValueError):
                projects.validate(self.root, self.uid, x)
        self.assertEqual(self.account()['available'], 30)

    def test_reference_and_three_d_credit_quote_match_actual_reservation(self):
        x = self.input(script='One.\nTwo.\nThree.', transition='slide',
                       storyboard=[{'visual': 'cube3d'}, {'visual': 'grid'}, {'visual': 'torus3d'}])
        quote = projects.quote(self.root, self.uid, x)
        self.assertEqual(quote['credits'], 5)
        p = projects.submit(self.db, self.root, self.uid, x, 'same-request')
        replay = projects.submit(self.db, self.root, self.uid, x, 'same-request')
        self.assertEqual(p['id'], replay['id'])
        self.assertEqual(p['credit_cost'], quote['credits'])
        self.assertEqual(self.account()['reserved'], 5)
        self.assertTrue(all(s['transition'] == 'slide' for s in p['storyboard']))

    def test_queue_state_overrides_uncommitted_ready_file(self):
        p = projects.submit(self.db, self.root, self.uid, self.input())
        folder = projects.workspace(self.root, self.uid)/'projects'/p['id']
        folder.mkdir(parents=True)
        (folder/'project.json').write_text(json.dumps(dict(p, status='ready')))
        (folder/'video.mp4').write_bytes(b'uncommitted output')
        self.assertFalse(projects.ready(self.db, self.root, self.uid, p['id']))
        listed = projects.listing(self.db, self.root, self.uid)
        self.assertEqual(len(listed), 1)
        self.assertEqual(listed[0]['status'], 'queued')
        self.assertFalse(projects.ready(self.db, self.root, self.other, p['id']))

    def test_legacy_interrupted_project_retry_is_idempotent_and_scoped(self):
        pid = uuid.uuid4().hex
        folder = projects.workspace(self.root, self.uid)/'projects'/pid
        folder.mkdir(parents=True)
        legacy = dict(id=pid, title='Old render', style='cinematic', scenes=['Old scene.'],
                      status='rendering', reference_style=None, storyboard=[])
        (folder/'project.json').write_text(json.dumps(legacy))
        p = projects.listing(self.db, self.root, self.uid)[0]
        self.assertEqual(p['status'], 'failed')
        self.assertTrue(p['legacy'])
        self.assertFalse(projects.ready(self.db, self.root, self.uid, pid))
        with self.assertRaises(ValueError):
            projects.retry(self.db, self.root, self.other, pid)
        first = projects.retry(self.db, self.root, self.uid, pid)
        second = projects.retry(self.db, self.root, self.uid, pid)
        self.assertEqual(first['id'], second['id'])
        self.assertNotEqual(first['id'], pid)
        self.assertEqual(first['status'], 'queued')
        self.assertEqual(self.account()['reserved'], 1)
        self.assertEqual(json.loads((folder/'project.json').read_text())['status'], 'rendering')

    def test_legacy_completed_project_is_readable_only_for_owner(self):
        pid = uuid.uuid4().hex
        folder = projects.workspace(self.root, self.uid)/'projects'/pid
        folder.mkdir(parents=True)
        (folder/'project.json').write_text(json.dumps(dict(id=pid, status='ready', scenes=['Done.'])))
        self.assertTrue(projects.ready(self.db, self.root, self.uid, pid))
        self.assertFalse(projects.ready(self.db, self.root, self.other, pid))
        with self.assertRaises(ValueError):
            projects.retry(self.db, self.root, self.uid, pid)


if __name__ == '__main__':
    unittest.main()
