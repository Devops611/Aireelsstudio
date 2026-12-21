"""Real SQLite queue/credit checks with deterministic measured-audio receipts.

Media bytes here are state-machine fixtures, not encoded-video evidence. Actual
render and PCM acceptance are tested separately by the renderer and HTTP probe.
"""
import copy
import json
import os
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

import billing
import database
import duration_render
import projects
import render_queue as queue
import render_worker


class PacingQueueTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        environment = patch.dict(os.environ, {'DATABASE_URL': '', 'BILLING_MODE': 'sandbox',
            'RENDER_LEASE_SECONDS': '60', 'RENDER_MAX_ATTEMPTS': '3', 'MAX_TIMELINE_SECONDS': '99999'})
        environment.start()
        self.addCleanup(environment.stop)
        self.db = lambda: database.connect(self.root / 'accounts.sqlite')
        database.configure(self.db)
        billing.init(self.db)
        queue.init(self.db)
        self.uid = uuid.uuid4().hex
        billing.ensure_account(self.db, self.uid)
        billing.sandbox_switch(self.db, self.uid, 'agency')

    def account(self):
        return billing.account(self.db, self.uid)

    def submit(self, **changes):
        return projects.submit(self.db, self.root, self.uid,
            {'script': 'Complete narration.', 'target_seconds': 17, 'pacing_mode': 'natural', **changes})

    def enqueue(self, spec, key=None):
        with self.db() as connection:
            connection.execute('BEGIN IMMEDIATE')
            return queue.enqueue(connection, self.uid, spec, key)

    def attempt(self, **changes):
        submitted = self.submit(**changes)
        job = queue.claim(self.db, 'pacing-fixture')
        self.assertEqual(job['id'], submitted['id'])
        folder = queue.attempt_directory(self.root, self.uid, job['id'], job['lease_token'])
        folder.mkdir(parents=True)
        for name in queue.ASSETS:
            (folder / name).write_bytes(b'queue-state-fixture')
        return job, folder

    def receipt(self, folder, samples=(48000,), minima=(0,), target=17, mode='natural'):
        measured = duration_render.allocate_frames(samples, minima, target, mode).receipt()
        return {**measured, 'container_duration': measured['duration'],
                'attempt_dir': str(folder), 'output_resolution': '1080x1920'}

    def assert_rejected(self, job, folder, result):
        with self.assertRaises(ValueError):
            queue.complete(self.db, job['id'], job['lease_token'], result, self.root)
        self.assertFalse((folder.parent / 'video.mp4').exists())
        self.assertEqual(self.account()['used'], 0)
        self.assertEqual(queue.get_job(self.db, self.uid, job['id'])['status'], 'rendering')

    def test_all_measured_modes_persist_fields_and_capture_only_once(self):
        for mode, target in (('exact', 17), ('natural', 17), ('exact', None)):
            with self.subTest(mode=mode, target=target):
                job, folder = self.attempt(pacing_mode=mode, target_seconds=target)
                result = self.receipt(folder, samples=(48001,), target=target, mode=mode)
                render_worker._check_result_timing(result, target, mode, [0])
                self.assertTrue(queue.complete(self.db, job['id'], job['lease_token'], result, self.root))
                public = queue.get_job(self.db, self.uid, job['id'])
                manifest = json.loads((folder.parent / 'project.json').read_text())
                for field in queue.TIMING_FIELDS:
                    self.assertEqual(public[field], result[field])
                    self.assertEqual(manifest[field], result[field])
                self.assertNotIn('attempt_dir', public)
                self.assertFalse(queue.complete(self.db, job['id'], job['lease_token'], result, self.root))
        self.assertEqual((self.account()['used'], self.account()['reserved']), (3, 0))

    def test_invalid_modes_and_targets_cannot_reserve_through_direct_queue(self):
        base = {'scenes': ['Complete narration.'], 'storyboard': [], 'target_seconds': 17}
        invalid = [dict(base, pacing_mode=mode) for mode in (None, True, 0, [], {}, 'auto', 'Natural')]
        invalid += [dict(base, pacing_mode='natural', target_seconds=target)
                    for target in (None, True, 0, 241, 240.0, '239', float('nan'))]
        for spec in invalid:
            with self.subTest(spec=spec), self.assertRaises(ValueError):
                self.enqueue(spec)
        self.assertEqual(queue.list_jobs(self.db, self.uid), [])
        self.assertEqual((self.account()['used'], self.account()['reserved']), (0, 0))
        for target in (239, 240):
            job = self.enqueue(dict(base, pacing_mode='natural', target_seconds=target))
            self.assertEqual(job['target_seconds'], target)
            queue.cancel(self.db, self.uid, job['id'])

    def test_legacy_mode_replay_normalizes_to_exact_and_changed_mode_is_new_identity(self):
        legacy = {'title': 'Legacy timing', 'scenes': ['Complete narration.'],
                  'storyboard': [], 'target_seconds': 17}
        submitted = self.enqueue(legacy, 'legacy-mode-replay')
        # Simulate a persisted v2.2 spec/fingerprint, before mode normalization.
        with self.db() as connection:
            connection.execute('UPDATE render_jobs SET spec=?,request_hash=? WHERE id=?',
                (json.dumps(legacy), queue._request_hash(legacy), submitted['id']))
        replay = self.enqueue(dict(legacy, pacing_mode='exact'), 'legacy-mode-replay')
        self.assertEqual((replay['id'], replay['pacing_mode']), (submitted['id'], 'exact'))
        with self.assertRaisesRegex(ValueError, 'Idempotency'):
            self.enqueue(dict(legacy, pacing_mode='natural'), 'legacy-mode-replay')
        self.assertEqual(self.account()['reserved'], 1)
        queue.cancel(self.db, self.uid, submitted['id'])
        natural = self.enqueue(dict(legacy, pacing_mode='natural'), 'natural-copy')
        self.assertNotEqual(natural['id'], submitted['id'])
        self.assertEqual(natural['credit_cost'], submitted['credit_cost'])

    def test_output_measurements_do_not_change_request_hash_or_pollute_queued_spec(self):
        spec = {'scenes': ['Complete narration.'], 'storyboard': [], 'target_seconds': 17,
                'pacing_mode': 'natural', 'speed': -10}
        original = copy.deepcopy(spec)
        job = self.enqueue(spec, 'measured-fields')
        enriched = dict(spec, **{key: 'untrusted output only' for key in queue.MEASURED_FIELDS})
        replay = self.enqueue(enriched, 'measured-fields')
        self.assertEqual(job['id'], replay['id'])
        fresh = self.enqueue(enriched, 'fresh-fields')
        with self.db() as connection:
            stored = json.loads(connection.execute('SELECT spec FROM render_jobs WHERE id=?', (fresh['id'],)).fetchone()[0])
        self.assertFalse(set(queue.MEASURED_FIELDS) & set(stored))
        self.assertEqual((stored['pacing_mode'], stored['speed']), ('natural', -10))
        self.assertEqual(spec, original)

    def test_malformed_natural_receipts_do_not_promote_or_spend_reserved_credits(self):
        job, folder = self.attempt()
        valid = self.receipt(folder)
        corruptions = [
            {'pacing_mode': 'exact'}, {'pacing_mode': None}, {'timing_mode': 'target'},
            {'target_seconds': 18}, {'actual_frames': True}, {'fps': True},
            {'duration': float('nan')}, {'narration_seconds': float('inf')},
            {'added_hold_seconds': True}, {'added_hold_seconds': -1},
            {'unused_target_seconds': None}, {'unused_target_seconds': 0},
            {'scene_timing': []}, {'actual_durations': [1, 1]},
            {'scene_timing': [dict(valid['scene_timing'][0], scene=2)]},
            {'scene_timing': [dict(valid['scene_timing'][0], frames=0)]},
            {'scene_timing': [dict(valid['scene_timing'][0], narration_seconds=.25)]},
            {'scene_timing': [dict(valid['scene_timing'][0], added_hold_seconds=float('nan'))]},
        ]
        for changes in corruptions:
            with self.subTest(changes=changes):
                self.assert_rejected(job, folder, dict(valid, **changes))
        missing = {key: value for key, value in valid.items()
                   if key not in ('pacing_mode', 'added_hold_seconds', 'unused_target_seconds', 'scene_timing')}
        self.assert_rejected(job, folder, missing)
        self.assertEqual(self.account()['reserved'], 1)
        self.assertTrue(queue.fail(self.db, job['id'], job['lease_token'], 'Invalid receipt; reserved credits released'))
        self.assertEqual((self.account()['used'], self.account()['reserved']), (0, 0))

    def test_natural_cannot_accept_exact_padding_even_with_consistent_report_totals(self):
        job, folder = self.attempt()
        padded = self.receipt(folder, mode='exact')
        padded.update(pacing_mode='natural', timing_mode='natural')
        with self.assertRaisesRegex(ValueError, 'surplus frames'):
            queue.complete(self.db, job['id'], job['lease_token'], padded, self.root)
        with self.assertRaises(duration_render.OutputTimingError):
            render_worker._check_result_timing(padded, 17, 'natural', [0])
        self.assertFalse((folder.parent / 'video.mp4').exists())
        self.assertEqual((self.account()['used'], self.account()['reserved']), (0, 1))

    def test_selected_container_ceiling_is_strict_in_both_modes(self):
        for mode in ('exact', 'natural'):
            job, folder = self.attempt(pacing_mode=mode, storyboard=[{'duration': 17}])
            result = self.receipt(folder, minima=(17,), mode=mode)
            self.assert_rejected(job, folder, dict(result, container_duration=17.0001))
            with self.assertRaises(duration_render.OutputTimingError):
                render_worker._check_result_timing(dict(result, container_duration=17.0001), 17, mode, [17])
            queue.cancel(self.db, self.uid, job['id'])

    def test_scene_minimums_and_natural_floor_survive_independent_receipt_guard(self):
        job, folder = self.attempt(script='First sentence.\nSecond sentence.',
            storyboard=[{'duration': 3.00001}, {'duration': 0}])
        result = self.receipt(folder, samples=(48000, 1601), minima=(3.00001, 0))
        self.assertEqual(result['scene_timing'][0]['frames'], 91)
        render_worker._check_result_timing(result, 17, 'natural', [3.00001, 0])
        self.assertTrue(queue.complete(self.db, job['id'], job['lease_token'], result, self.root))
        floor_job, floor_folder = self.attempt(target_seconds=1)
        floor = self.receipt(floor_folder, samples=(1,), target=1)
        self.assertEqual((floor['actual_frames'], floor['duration']), (30, 1))
        render_worker._check_result_timing(floor, 1, 'natural', [0])
        self.assertTrue(queue.complete(self.db, floor_job['id'], floor_job['lease_token'], floor, self.root))

    def test_retry_retains_mode_and_invalid_legacy_natural_job_cannot_reserve_again(self):
        job = self.submit()
        queue.cancel(self.db, self.uid, job['id'])
        retried = queue.retry(self.db, self.uid, job['id'])
        self.assertEqual((retried['pacing_mode'], retried['target_seconds']), ('natural', 17))
        queue.cancel(self.db, self.uid, job['id'])
        with self.db() as connection:
            connection.execute('UPDATE render_jobs SET spec=? WHERE id=?',
                (json.dumps({'scenes': ['Complete narration.'], 'pacing_mode': 'natural',
                             'target_seconds': None}), job['id']))
        with self.assertRaises(ValueError):
            queue.retry(self.db, self.uid, job['id'])
        self.assertEqual((self.account()['used'], self.account()['reserved']), (0, 0))


if __name__ == '__main__':
    unittest.main()
