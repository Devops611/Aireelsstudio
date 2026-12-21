"""v2.1 real gateway HTTP regressions with simulated provider responses only."""
import copy
import hashlib
import json
import os
import time
import unittest
import uuid

from scripts.publishing_pilot import PilotHarness, PLATFORMS


class V21HTTP(unittest.TestCase):
    def setUp(self):
        self.pilot = PilotHarness()
        self.pilot.__enter__()
        self.addCleanup(self.pilot.__exit__, None, None, None)
        self.owner = self.pilot.register()
        self.workspace = self.pilot.team(self.owner)
        self.project = self.pilot.source(self.workspace)
        self.pilot.connect(self.workspace)
        self.targets = self.pilot.discover(self.owner, self.workspace)

    def tearDown(self):
        self.assertEqual(self.pilot.network_blocks, [], 'External provider networking was attempted')

    def expect(self, status, path, body=None, user=None, **kwargs):
        return self.pilot.expect(status, path, body, user=user or self.owner,
                                 workspace=self.workspace, **kwargs)

    def payload(self, mode='now', providers=PLATFORMS):
        return self.pilot.payload(self.project, self.targets, mode, providers)

    def jobs(self):
        return self.expect(200, '/api/publish')

    def test_provider_capabilities_and_target_lists_require_auth_and_hide_tokens(self):
        self.assertEqual(self.pilot.call('/api/publish/providers')[0], 401)
        self.assertEqual(self.pilot.call('/api/social/targets')[0], 401)
        self.assertEqual(self.pilot.call('/api/publish/preflight', self.payload())[0], 401)
        before = len(self.pilot.remote.calls)
        providers = self.expect(200, '/api/publish/providers')
        self.assertEqual({item['provider'] for item in providers if item['adapter_available']}, set(PLATFORMS))
        self.assertEqual({item['provider'] for item in providers if not item['adapter_available']}, {'tiktok', 'twitter'})
        self.assertTrue(all(item['live_enabled'] for item in providers))
        targets = self.expect(200, '/api/social/targets')
        self.assertEqual({item['provider'] for item in targets}, set(PLATFORMS))
        self.assertEqual(len(self.pilot.remote.calls), before)
        encoded = json.dumps(targets) + json.dumps(self.expect(200, '/api/social'))
        for secret in ('fixture-member-token', 'fixture-page-token', 'refresh_token', 'access_token'):
            self.assertNotIn(secret, encoded)
        self.assertTrue(all('publishing untested' in item['verification_scope'] for item in targets))

    def test_social_discovery_is_owner_admin_only_while_targets_are_member_readable(self):
        admin = self.pilot.member(self.workspace, 'admin')
        editor = self.pilot.member(self.workspace, 'editor')
        viewer = self.pilot.member(self.workspace, 'viewer')
        before = len(self.pilot.remote.calls)
        for user in (editor, viewer):
            self.expect(200, '/api/social/targets', user=user)
            self.expect(403, '/api/social/discover', {'provider': 'linkedin'}, user=user)
            self.expect(403, '/api/social/disconnect', {'provider': 'linkedin'}, user=user)
        self.assertEqual(len(self.pilot.remote.calls), before)
        for user in (self.owner, admin):
            result = self.expect(200, '/api/social/discover', {'provider': 'linkedin'}, user=user)
            self.assertEqual(result[0]['id'], self.targets['linkedin'])
        self.assertEqual(len(self.pilot.remote.calls), before + 2)
        self.expect(403, '/api/publish/preflight', self.payload(), user=viewer)
        self.expect(200, '/api/publish/preflight', self.payload(), user=editor)

    def test_preflight_probes_real_mp4_and_makes_no_provider_request(self):
        before = len(self.pilot.remote.calls)
        report = self.expect(200, '/api/publish/preflight', self.payload())
        self.assertTrue(report['ready'])
        self.assertEqual((report['media']['width'], report['media']['height']), (1080, 1920))
        self.assertEqual((report['media']['video_codec'], report['media']['audio_codec']), ('h264', 'aac'))
        self.assertEqual(report['media']['fps'], 30.0)
        self.assertGreater(report['media']['duration'], 3)
        path = self.pilot.state / self.workspace / 'projects' / self.project / 'video.mp4'
        self.assertEqual(report['source_sha256'], hashlib.sha256(path.read_bytes()).hexdigest())
        self.assertEqual(len(self.pilot.remote.calls), before)
        self.assertEqual(len(report['platforms']), 4)
        for item in report['platforms']:
            self.assertEqual(item['target']['target_id'], self.targets[item['provider']])
            self.assertTrue(item['target']['generation'])
            self.assertTrue(item['normalized_metadata']['visibility'])
        invalid = self.payload(providers=('youtube',))
        del invalid['metadata']['youtube']['visibility']
        rejected = self.expect(200, '/api/publish/preflight', invalid)
        self.assertFalse(rejected['ready'])
        self.assertTrue(rejected['platforms'][0]['issues'])
        self.assertEqual(len(self.pilot.remote.calls), before)

    def test_approval_requires_explicit_consent_verified_target_audience_and_disclosures(self):
        base = self.payload(providers=('youtube',))
        variants = []
        for consent in (None, False, 'true'):
            value = copy.deepcopy(base); value['consent'] = consent; variants.append(value)
        missing_target = copy.deepcopy(base); missing_target['targets'] = {}; variants.append(missing_target)
        arbitrary_target = copy.deepcopy(base); arbitrary_target['targets']['youtube'] = 'f' * 32; variants.append(arbitrary_target)
        for required in ('visibility', 'made_for_kids', 'contains_synthetic_media'):
            value = copy.deepcopy(base); del value['metadata']['youtube'][required]; variants.append(value)
        unknown_author = copy.deepcopy(base); unknown_author['metadata']['youtube']['author'] = 'someone'; variants.append(unknown_author)
        before = len(self.pilot.remote.calls)
        for value in variants:
            with self.subTest(settings=value):
                error = self.expect(400, '/api/publish', value)
                self.assertLessEqual(len(error['error']), 300)
        self.assertEqual(self.jobs(), [])
        self.assertEqual(len(self.pilot.remote.calls), before)

    def test_editor_can_edit_drafts_with_revision_but_owner_must_approve(self):
        editor = self.pilot.member(self.workspace, 'editor')
        payload = self.payload('draft', providers=('youtube',))
        jid = self.expect(201, '/api/publish', payload, user=editor)['ids'][0]
        first = self.jobs()[0]
        self.assertEqual(first['status'], 'draft'); self.assertIsNone(first['approved_by'])
        changed = dict(payload['metadata']['youtube'], title='Editor reviewed this draft')
        edit = {'id': jid, 'metadata': changed, 'target_id': self.targets['youtube'], 'revision': first['revision']}
        self.expect(200, '/api/publish/draft', edit, user=editor)
        self.expect(400, '/api/publish/draft', edit, user=editor)
        self.expect(400, '/api/publish/draft', {k: v for k, v in edit.items() if k != 'revision'}, user=editor)
        current = self.jobs()[0]
        self.assertNotEqual(current['revision'], first['revision'])
        self.assertEqual(json.loads(current['metadata'])['title'], changed['title'])
        approval = {'id': jid, 'action': 'submit', 'consent': True,
                    'target_id': self.targets['youtube'], 'metadata': changed, 'revision': current['revision']}
        self.expect(403, '/api/publish/action', approval, user=editor)
        self.expect(403, '/api/publish', self.payload(providers=('youtube',)), user=editor)
        self.expect(400, '/api/publish/action', {'id': jid, 'action': 'submit'})
        self.expect(400, '/api/publish/action', dict(approval, revision=first['revision']))
        preserved = self.jobs()[0]
        self.assertEqual(preserved['status'], 'draft')
        self.assertEqual(preserved['target_id'], self.targets['youtube'])
        self.assertEqual(json.loads(preserved['metadata'])['title'], changed['title'])
        self.expect(200, '/api/publish/action', approval)
        approved = self.jobs()[0]
        self.assertEqual((approved['status'], approved['approved_by']), ('queued', self.owner['id']))
        self.expect(400, '/api/publish/draft', dict(edit, revision=current['revision']), user=editor)

    def test_admin_can_approve_and_viewer_cannot_create_a_draft(self):
        admin = self.pilot.member(self.workspace, 'admin')
        viewer = self.pilot.member(self.workspace, 'viewer')
        self.expect(403, '/api/publish', self.payload('draft'), user=viewer)
        created = self.expect(201, '/api/publish', self.payload(providers=('linkedin',)), user=admin)
        job = self.jobs()[0]
        self.assertEqual(job['id'], created['ids'][0])
        self.assertEqual(job['approved_by'], admin['id'])
        self.assertEqual(job['status'], 'queued')

    def test_multi_platform_request_is_idempotent_and_different_settings_are_rejected(self):
        payload = self.payload()
        headers = {'Idempotency-Key': 'http-four-platforms-001'}
        first = self.expect(201, '/api/publish', payload, headers=headers)
        repeated = self.expect(201, '/api/publish', payload, headers=headers)
        self.assertEqual(repeated, first)
        self.assertEqual(len(set(first['ids'])), 4)
        altered = copy.deepcopy(payload); altered['metadata']['youtube']['title'] = 'Changed approved title'
        self.expect(400, '/api/publish', altered, headers=headers)
        self.assertEqual(len(self.jobs()), 4)
        with self.pilot.db() as c:
            options = c.execute('SELECT settings,approved_by,approval_hash FROM publish_options').fetchall()
        self.assertTrue(all(row[1] == self.owner['id'] and row[2] for row in options))
        self.assertTrue(all(json.loads(row[0])['source_sha256'] for row in options))

    def test_legacy_and_unapproved_queued_jobs_are_reviewed_without_provider_effects(self):
        draft = self.expect(201, '/api/publish', self.payload('draft', providers=('youtube',)))['ids'][0]
        legacy = uuid.uuid4().hex
        with self.pilot.db() as c:
            c.execute("UPDATE publish_jobs SET status='queued' WHERE id=?", (draft,))
            c.execute('INSERT INTO publish_jobs VALUES(?,?,?,?,?,?,?,?)',
                      (legacy, self.workspace, self.project, 'linkedin', '{}', int(time.time()), 'queued', ''))
        before = len(self.pilot.remote.calls)
        self.pilot.pump()
        self.assertEqual({item['id']: item['status'] for item in self.jobs()}, {draft: 'review', legacy: 'review'})
        self.assertEqual(len(self.pilot.remote.calls), before)
        for jid in (draft, legacy):
            self.expect(400, '/api/publish/action', {'id': jid, 'action': 'retry', 'consent': True})

    def test_live_disabled_preflight_approval_and_dispatch_remain_guarded(self):
        os.environ['ENABLE_LIVE_PUBLISH'] = '0'
        self.assertTrue(all(not item['live_enabled'] for item in self.expect(200, '/api/publish/providers')))
        self.assertFalse(self.expect(200, '/api/publish/preflight', self.payload())['ready'])
        self.expect(400, '/api/publish', self.payload())
        draft = self.expect(201, '/api/publish', self.payload('draft', providers=('linkedin',)))['ids'][0]
        self.expect(400, '/api/publish/action', {'id': draft, 'action': 'submit', 'consent': True})
        os.environ['ENABLE_LIVE_PUBLISH'] = '1'
        queued = self.expect(201, '/api/publish', self.payload(providers=('youtube',)))['ids'][0]
        os.environ['ENABLE_LIVE_PUBLISH'] = '0'
        before = len(self.pilot.remote.calls)
        self.pilot.pump()
        result = {item['id']: item for item in self.jobs()}[queued]
        self.assertEqual(result['status'], 'failed')
        self.assertTrue(result['safe_retry'])
        self.assertIn('disabled', result['detail'])
        self.assertEqual(len(self.pilot.remote.calls), before)

    def test_role_revocation_after_approval_blocks_dispatch(self):
        admin = self.pilot.member(self.workspace, 'admin')
        self.expect(201, '/api/publish', self.payload(providers=('youtube',)), user=admin)
        with self.pilot.db() as c:
            c.execute("UPDATE workspace_members SET role='editor' WHERE workspace=? AND uid=?", (self.workspace, admin['id']))
        before = len(self.pilot.remote.calls)
        self.pilot.pump()
        self.assertEqual(self.jobs()[0]['status'], 'review')
        self.assertEqual(len(self.pilot.remote.calls), before)

    def test_approved_file_hash_is_checked_before_any_provider_write(self):
        self.expect(201, '/api/publish', self.payload(providers=('youtube',)))
        path = self.pilot.state / self.workspace / 'projects' / self.project / 'video.mp4'
        with path.open('ab') as stream:
            stream.write(b'changed after consent')
        before = len(self.pilot.remote.calls)
        self.pilot.pump()
        job = self.jobs()[0]
        self.assertEqual(job['status'], 'failed')
        self.assertIn('changed after approval', job['detail'])
        self.assertEqual(len(self.pilot.remote.calls), before)

    def test_stale_workspace_and_oversized_request_key_errors_are_bounded(self):
        for stale in (self.owner['id'], 'x' * 12000):
            status, value, _ = self.pilot.call('/api/publish/providers', user=self.owner,
                                               headers={'X-Workspace-ID': stale})
            self.assertEqual(status, 409)
            self.assertEqual(value['code'], 'workspace_changed')
            self.assertLess(len(json.dumps(value)), 400)
            self.assertNotIn(stale, json.dumps(value))
        status, value, _ = self.pilot.call('/api/publish', self.payload('draft'), user=self.owner)
        self.assertEqual(status, 409); self.assertEqual(value['code'], 'workspace_header_required')
        bad_key = 'x' * 12000
        error = self.expect(400, '/api/publish', self.payload('draft'), headers={'Idempotency-Key': bad_key})
        self.assertLessEqual(len(error['error']), 300)
        self.assertNotIn(bad_key, json.dumps(error))
        self.assertEqual(self.jobs(), [])

    def test_uncertain_linkedin_post_is_never_automatically_reissued(self):
        self.pilot.remote.fail_linkedin_post = True
        self.expect(201, '/api/publish', self.payload(providers=('linkedin',)))
        self.pilot.pump()
        job = self.jobs()[0]
        self.assertEqual(job['status'], 'review')
        self.assertFalse(job['safe_retry'])
        self.assertEqual(job['url'], '')
        posts = [call for call in self.pilot.remote.calls if call['method'] == 'POST' and call['path'] == '/rest/posts']
        self.assertEqual(len(posts), 1)
        count = len(self.pilot.remote.calls)
        self.assertEqual(self.pilot.pump(), [])
        self.expect(400, '/api/publish/action', {'id': job['id'], 'action': 'retry', 'consent': True})
        self.assertEqual(len(self.pilot.remote.calls), count)
        self.assertNotIn('fixture-member-token', json.dumps(job))

    def test_four_real_adapters_stream_demo_and_finish_from_durable_checkpoints(self):
        report = self.expect(200, '/api/publish/preflight', self.payload())
        self.expect(201, '/api/publish', self.payload())
        transitions = self.pilot.pump()
        self.assertTrue(any('processing' in states.values() for states in transitions))
        expected = {'youtube': 'uploaded_private', 'facebook': 'published', 'instagram': 'published', 'linkedin': 'published'}
        self.assertEqual({job['provider']: job['status'] for job in self.jobs()}, expected)
        for job in self.jobs():
            self.assertTrue(job['remote_id']); self.assertTrue(job['url'].startswith('https://'))
        for provider in PLATFORMS:
            parts = [item for item in self.pilot.remote.uploads if item['provider'] == provider]
            prepared = self.pilot.remote.prepared_files[provider]
            self.assertEqual(sum(item['bytes'] for item in parts), prepared['size'])
            if provider != 'linkedin':
                self.assertEqual(parts[0]['sha256'], prepared['sha256'])
            else:
                self.assertEqual(len(parts), 2)
                self.assertTrue(all(not item['authorization_supplied'] for item in parts))
            if provider in ('youtube', 'linkedin'):
                self.assertEqual(prepared['sha256'], report['source_sha256'])
            else:
                self.assertEqual((prepared['width'], prepared['height'], prepared['fps']), (1080, 1920, 30.0))
                self.assertEqual((prepared['audio_sample_rate'], prepared['audio_channels']), (48000, 2))
                self.assertGreaterEqual(prepared['audio_bit_rate'], 128000)
        with self.pilot.db() as c:
            checkpoints = c.execute('SELECT checkpoint,external_write,lease FROM publish_delivery').fetchall()
        self.assertEqual(len(checkpoints), 4)
        from social import vault
        for encrypted, _, lease in checkpoints:
            self.assertTrue(encrypted); self.assertEqual(lease, '')
            self.assertNotIn(b'fixture-member-token', bytes(encrypted))
            self.assertNotIn(b'fixture-page-token', bytes(encrypted))
            decoded = json.loads(vault().decrypt(bytes(encrypted)))
            self.assertIn(decoded['provider'], PLATFORMS)
            self.assertNotIn('fixture-member-token', json.dumps(decoded))
            self.assertNotIn('fixture-page-token', json.dumps(decoded))
        before = len(self.pilot.remote.calls)
        self.assertEqual(self.pilot.pump(), [])
        self.assertEqual(len(self.pilot.remote.calls), before)


if __name__ == '__main__':
    unittest.main()
