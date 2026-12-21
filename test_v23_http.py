"""Pacing choices across the actual authenticated HTTP and durable queue paths.

The inherited harness forbids provider networking and disables render workers.
Real media acceptance is in scripts/verify_pacing.py.
"""
import unittest

import test_v20_http as prior_http


class PacingHTTP(unittest.TestCase):
    def setUp(self):
        self.h = prior_http.V20HTTP(methodName='runTest')
        self.h.setUp()
        self.addCleanup(self.h.doCleanups)
        self.addCleanup(self.h.tearDown)
        self.owner = self.h.register('pacing-owner', verified=True)

    def request(self, status, path, payload=None, **options):
        options.setdefault('user', self.owner)
        return self.h.expect(status, path, payload, **options)

    def cancel(self, job):
        self.request(200, '/api/jobs/action', {'id': job['id'], 'action': 'cancel'})

    def test_capabilities_and_both_prepare_modes_are_truthful(self):
        limits = self.request(200, '/api/video/capabilities')
        self.assertEqual(limits['pacing_modes'], ['exact', 'natural'])
        self.assertEqual(limits['default_pacing_mode'], 'natural')
        reports = {}
        for mode in ('exact', 'natural'):
            spec = {'script': 'Keep every spoken word.', 'target_seconds': 137,
                    'pacing_mode': mode}
            prepared = self.request(200, '/api/script/prepare', spec)
            report = prepared['fit_report']
            self.assertEqual(prepared['pacing_mode'], mode)
            self.assertEqual(report['basis'], 'heuristic')
            self.assertEqual(report['pacing_mode'], mode)
            self.assertEqual(report['target_seconds'], 137)
            self.assertEqual([s['narration'] for s in prepared['scenes']], [spec['script']])
            self.assertEqual(report['estimated_speech_seconds'], prepared['estimated_speech_seconds'])
            reports[mode] = report
        self.assertEqual(reports['exact']['estimated_output_seconds'], 137)
        self.assertEqual(reports['exact']['status'], 'substantial_holds')
        self.assertLess(reports['natural']['estimated_output_seconds'], 137)
        self.assertLess(reports['natural']['estimated_added_hold_seconds'],
                        reports['exact']['estimated_added_hold_seconds'])
        self.assertEqual(self.request(200, '/api/projects'), [])
        self.assertEqual(self.request(200, '/api/billing')['reserved'], 0)

    def test_invalid_modes_and_missing_natural_limit_never_reserve(self):
        invalid = [dict(script='Hello.', target_seconds=17, pacing_mode=value)
                   for value in (None, True, False, 1, 0, [], {}, 'auto', 'Natural', '')]
        invalid.extend(dict(script='Hello.', pacing_mode='natural', **target)
                       for target in ({}, {'target_seconds': None}, {'target_seconds': 241}))
        for payload in invalid:
            with self.subTest(payload=payload):
                for endpoint in ('/api/script/prepare', '/api/projects/quote', '/api/projects'):
                    self.request(400, endpoint, payload)
        self.assertEqual(self.request(200, '/api/projects'), [])
        bill = self.request(200, '/api/billing')
        self.assertEqual((bill['used'], bill['reserved']), (0, 0))

    def test_combined_scene_requirement_is_visible_before_render(self):
        second = ' '.join(['clear ideas'] * 9) + '.'
        prepared = self.request(200, '/api/script/prepare', {
            'script': 'Hi.\n' + second, 'target_seconds': 15, 'pacing_mode': 'natural',
            'storyboard': [{'duration': 10}, {'duration': 0}]})
        report = prepared['fit_report']
        self.assertLess(report['estimated_speech_seconds'], 15)
        self.assertGreater(report['estimated_required_seconds'], 15)
        self.assertEqual(report['status'], 'likely_overflow')
        self.assertIsNone(report['estimated_output_seconds'])
        self.assertIsNone(report['estimated_added_hold_seconds'])
        self.assertGreater(report['suggested_target_seconds'], 15)
        self.assertEqual(report['scenes'][0]['minimum_seconds'], 10)
        self.assertEqual(self.request(200, '/api/billing')['reserved'], 0)

    def test_pacing_is_immutable_identity_but_default_exact_replay_is_compatible(self):
        spec = {'script': 'A complete short story.', 'target_seconds': 17}
        headers = {'Idempotency-Key': 'same-script-exact-pacing'}
        old = self.request(201, '/api/projects', spec, headers=headers)
        replay = self.request(201, '/api/projects', dict(spec, pacing_mode='exact'), headers=headers)
        self.assertEqual(old['id'], replay['id'])
        self.assertEqual(replay['pacing_mode'], 'exact')
        self.request(400, '/api/projects', dict(spec, pacing_mode='natural'), headers=headers)
        self.assertEqual(self.request(200, '/api/billing')['reserved'], 1)
        self.cancel(old)
        natural = self.request(201, '/api/projects', dict(spec, pacing_mode='natural'),
                               headers={'Idempotency-Key': 'same-script-natural-copy'})
        self.assertNotEqual(natural['id'], old['id'])
        self.assertEqual(natural['pacing_mode'], 'natural')
        self.assertEqual(natural['target_seconds'], 17)
        self.cancel(natural)
        self.assertEqual(self.request(200, '/api/billing')['reserved'], 0)

    def test_boundary_targets_and_legacy_automatic_remain_available(self):
        for target in (1, 239, 240):
            spec = {'script': 'Hi.', 'target_seconds': target, 'pacing_mode': 'natural'}
            prepared = self.request(200, '/api/script/prepare', spec)
            self.assertEqual(prepared['fit_report']['target_seconds'], target)
            job = self.request(201, '/api/projects', spec)
            self.assertEqual((job['target_seconds'], job['pacing_mode']), (target, 'natural'))
            self.cancel(job)
        legacy = self.request(201, '/api/projects', {'script': 'Legacy automatic narration.'})
        self.assertIsNone(legacy['target_seconds'])
        self.assertEqual(legacy['pacing_mode'], 'exact')
        self.cancel(legacy)

    def test_director_batch_and_campaign_propagate_selected_mode(self):
        generated = self.request(200, '/api/plan', {
            'topic': 'Creative habits', 'duration': 67, 'pacing_mode': 'natural', 'speed': -30})
        self.assertEqual(generated['pacing_mode'], 'natural')
        self.assertEqual(generated['fit_report']['basis'], 'heuristic')
        self.assertEqual(generated['fit_report']['target_seconds'], 67)
        batch = self.request(201, '/api/batch', {
            'topic': 'Creative habits', 'duration': 67, 'pacing_mode': 'natural',
            'count': 1, 'provider': 'template', 'speed': -30})
        self.assertEqual(batch['jobs'][0]['pacing_mode'], 'natural')
        self.assertEqual(batch['jobs'][0]['target_seconds'], 67)
        self.cancel(batch['jobs'][0])
        common = {'topic': 'Useful creative ideas', 'start': '2026-12-15', 'days': 1,
                  'providers': ['youtube'], 'language': 'en', 'duration': 137,
                  'pacing_mode': 'natural', 'speed': 0}
        strategy = self.request(200, '/api/strategy', common)
        self.assertEqual(strategy['items'][0]['production']['pacing_mode'], 'natural')
        campaign = self.request(201, '/api/campaign', dict(common, name='Natural narration', limit=1))
        self.request(200, '/api/campaign/action', {'id': campaign['id'], 'action': 'dispatch'})
        task = self.request(200, '/api/agent')[0]
        self.request(200, '/api/agent/action', {'id': task['id'], 'action': 'render'})
        jobs = self.request(200, '/api/projects')
        queued = [job for job in jobs if job['status'] == 'queued']
        self.assertEqual(len(queued), 1)
        self.assertEqual(queued[0]['pacing_mode'], 'natural')
        self.assertEqual(queued[0]['target_seconds'], 137)

    def test_natural_prepare_respects_workspace_access_and_quote_cost(self):
        workspace = self.h.team(self.owner)
        viewer = self.h.register('pacing-viewer', verified=True)
        editor = self.h.register('pacing-editor', verified=True)
        self.h.join(self.owner, workspace, viewer, 'viewer')
        self.h.join(self.owner, workspace, editor, 'editor')
        spec = {'script': 'Every word.\nA second scene.', 'target_seconds': 30,
                'pacing_mode': 'natural', 'storyboard': [{'visual': 'cube3d'}, {}]}
        self.request(403, '/api/script/prepare', spec, user=viewer, workspace=workspace)
        report = self.request(200, '/api/script/prepare', spec, user=editor, workspace=workspace)
        self.assertEqual(report['fit_report']['pacing_mode'], 'natural')
        natural = self.request(200, '/api/projects/quote', spec, user=editor, workspace=workspace)
        exact = self.request(200, '/api/projects/quote', dict(spec, pacing_mode='exact'),
                             user=editor, workspace=workspace)
        self.assertEqual(natural['credits'], 3)
        self.assertEqual(natural['credits'], exact['credits'])
        self.assertEqual(natural['pacing_mode'], 'natural')
        self.request(409, '/api/script/prepare', spec, workspace=self.owner['id'])


if __name__ == '__main__':
    unittest.main()
