"""Custom duration through real HTTP, authorization and durable submissions.

Workers are deliberately stopped here. Actual narration/media/credit completion
is exercised by scripts/verify_custom_duration.py and the renderer tests.
"""
import json
import unittest

import test_v20_http as prior_http


class CustomDurationHTTP(unittest.TestCase):
    def setUp(self):
        self.h = prior_http.V20HTTP(methodName='runTest')
        self.h.setUp()
        self.addCleanup(self.h.doCleanups)
        self.addCleanup(self.h.tearDown)
        self.owner = self.h.register('duration-owner', verified=True)

    def request(self, status, path, payload=None, **options):
        options.setdefault('user', self.owner)
        return self.h.expect(status, path, payload, **options)

    def test_capabilities_and_assets_are_served_with_current_limits(self):
        self.h.expect(401, '/api/video/capabilities')
        self.h.expect(401, '/api/script/prepare', {'script': 'Hello', 'target_seconds': 17})
        limits = self.request(200, '/api/video/capabilities')
        self.assertEqual((limits['min_duration_seconds'], limits['max_duration_seconds']), (1, 240))
        self.assertEqual((limits['max_script_characters'], limits['max_scenes'], limits['fps']), (12000, 40, 30))
        self.assertEqual(self.h.expect(200, '/healthz')['version'], '2.7.0')
        for asset in ('creator.js', 'production.js', 'video-duration.js'):
            with self.subTest(asset=asset):
                self.assertTrue(self.h.expect(200, '/' + asset))
        creator = self.request(200, '/creator')
        self.assertIn(b'id="target-seconds"', creator)
        self.assertIn(b'/workspace-context.js', creator)
        self.assertEqual(creator, self.request(200, '/index.html'))

    def test_invalid_targets_rejected_before_jobs_or_reservations(self):
        for value in (0, -1, 241, 300, 600, True, 1.5, '240', float('nan'), float('inf')):
            with self.subTest(value=value):
                spec = {'script': 'Complete narration.', 'target_seconds': value}
                self.request(400, '/api/script/prepare', spec)
                self.request(400, '/api/projects/quote', spec)
                self.request(400, '/api/projects', spec)
        self.assertEqual(self.request(200, '/api/projects'), [])
        bill = self.request(200, '/api/billing')
        self.assertEqual((bill['available'], bill['reserved'], bill['used']), (30, 0, 0))

    def test_whole_unicode_script_round_trip_and_quote_use_all_scenes(self):
        original = ('বাংলা গল্প মানুষকে নতুন ভাবনা শেখায়। ' * 250).strip()
        self.assertGreater(len(original), 1200)
        self.assertLessEqual(len(original), 12000)
        prepared = self.request(200, '/api/script/prepare', {'script': original, 'target_seconds': 240})
        narration = '\n'.join(scene['narration'] for scene in prepared['scenes'])
        self.assertEqual(''.join(original.split()), ''.join(narration.split()))
        self.assertLessEqual(len(prepared['scenes']), 40)
        self.assertTrue(all(len(scene['narration']) <= 300 for scene in prepared['scenes']))
        self.assertIsInstance(prepared['warnings'], list)
        spec = {'title': 'Complete Bengali script', 'script': narration,
                'storyboard': prepared['scenes'], 'target_seconds': 240, 'language': 'bn'}
        # Exercise JSON's escaped Unicode transport, not only compact browser UTF-8.
        self.assertGreater(len(json.dumps(spec).encode()), 50000)
        quote = self.request(200, '/api/projects/quote', spec)
        self.assertEqual(quote['scenes'], len(prepared['scenes']))
        self.request(200, '/api/billing/sandbox', {'plan': 'pro'})
        job = self.request(201, '/api/projects', spec)
        self.assertEqual(job['target_seconds'], 240)
        self.assertEqual(job['scenes'], [s['narration'] for s in prepared['scenes']])
        self.assertEqual(job['credit_cost'], quote['credits'])
        self.assertEqual(self.request(200, '/api/billing')['reserved'], quote['credits'])

    def test_custom_integer_boundaries_and_idempotency_include_target(self):
        for seconds in (1, 17, 239, 240):
            with self.subTest(seconds=seconds):
                spec = {'script': 'Hello.', 'target_seconds': seconds}
                key = {'Idempotency-Key': 'duration-boundary-' + str(seconds)}
                job = self.request(201, '/api/projects', spec, headers=key)
                repeat = self.request(201, '/api/projects', spec, headers=key)
                self.assertEqual(job['id'], repeat['id'])
                self.assertEqual(job['target_seconds'], seconds)
                changed = dict(spec, target_seconds=seconds - 1 if seconds > 1 else 2)
                self.request(400, '/api/projects', changed, headers=key)
                self.request(200, '/api/jobs/action', {'id': job['id'], 'action': 'cancel'})
        bill = self.request(200, '/api/billing')
        self.assertEqual((bill['available'], bill['reserved'], bill['used']), (30, 0, 0))

    def test_prepare_checks_workspace_role_and_stale_tab(self):
        workspace = self.h.team(self.owner)
        viewer = self.h.register('duration-viewer', verified=True)
        editor = self.h.register('duration-editor', verified=True)
        self.h.join(self.owner, workspace, viewer, 'viewer')
        self.h.join(self.owner, workspace, editor, 'editor')
        spec = {'script': 'A complete short story.', 'target_seconds': 17}
        self.request(200, '/api/video/capabilities', user=viewer, workspace=workspace)
        self.request(403, '/api/script/prepare', spec, user=viewer, workspace=workspace)
        self.request(200, '/api/script/prepare', spec, user=editor, workspace=workspace)
        self.request(409, '/api/script/prepare', spec, workspace=self.owner['id'])
        self.request(409, '/api/script/prepare', spec)

    def test_scene_minima_cannot_override_target_or_hard_limit(self):
        for target, minima in ((17, [9, 9]), (240, [121, 120]), (None, [121, 120])):
            with self.subTest(target=target):
                payload = {'script': 'First.\nSecond.', 'target_seconds': target,
                           'storyboard': [{'duration': minimum} for minimum in minima]}
                self.request(400, '/api/projects/quote', payload)
                self.request(400, '/api/projects', payload)
        self.assertEqual(self.request(200, '/api/billing')['reserved'], 0)

    def test_batch_strategy_and_campaign_keep_user_duration(self):
        batch = self.request(201, '/api/batch', {
            'topic': 'Small creative habits', 'duration': 67, 'count': 1,
            'provider': 'template', 'style': 'minimal'})
        self.assertEqual(batch['jobs'][0]['target_seconds'], 67)
        self.request(200, '/api/jobs/action', {'id': batch['jobs'][0]['id'], 'action': 'cancel'})
        common = {'topic': 'Creative ideas', 'start': '2026-12-15', 'days': 1,
                  'providers': ['youtube'], 'language': 'en', 'duration': 137}
        strategy = self.request(200, '/api/strategy', common)
        self.assertEqual(strategy['items'][0]['production']['duration'], 137)
        campaign = self.request(201, '/api/campaign', dict(common, name='Timed campaign', limit=1))
        self.request(200, '/api/campaign/action', {'id': campaign['id'], 'action': 'dispatch'})
        task = self.request(200, '/api/agent')[0]
        self.request(200, '/api/agent/action', {'id': task['id'], 'action': 'render'})
        queued = [p for p in self.request(200, '/api/projects') if p['status'] == 'queued']
        self.assertEqual(len(queued), 1)
        self.assertEqual(queued[0]['target_seconds'], 137)
        self.request(400, '/api/strategy', dict(common, duration=241))
        self.request(400, '/api/batch', {'topic': 'Limit', 'duration': 241, 'count': 1})


if __name__ == '__main__':
    unittest.main()
