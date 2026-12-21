"""SQLite publishing/approval regressions with real adapters and no provider I/O.

Gateway schema/account/workspace helpers and encrypted social records are real.
Only media probing and HTTP provider replies are fixtures. The opaque local file
exercises hashes, copies and upload streams; it is not an encoding acceptance test.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import copy
import json
import os
from pathlib import Path
import shutil
import tempfile
import time
import unittest
from unittest import mock
import uuid

from cryptography.fernet import Fernet
import gateway
import publishing
import social
import workspaces
from provider_common import ProviderError, ProviderTransportError


TOKEN = 'local-publishing-fixture-token'
PAGE_TOKEN = 'local-page-fixture-token'
FACEBOOK_OPEN = {'video_id': '99001', 'upload_url': 'https://rupload.facebook.com/video-upload/v27.0/99001'}
FACEBOOK_PUBLISHED = {'status': {'video_status': 'ready', 'publishing_phase': {'publish_status': 'published'}}}
INSTAGRAM_OPEN = {'id': '88001', 'uri': 'https://rupload.facebook.com/ig-api-upload/v27.0/88001'}
TEXT = {'title': 'Approved studio video', 'description': 'A clear idea (with details).', 'hashtags': '#studio #video',
        'visibility': 'public', 'is_ai_generated': True}


def reply(data):
    return {'status': 200, 'headers': {}, 'data': data}


class ProviderLedger:
    """One shared response ledger; each worker gets a fresh fenced transport."""
    def __init__(self, *responses, before_mark=None):
        self.responses = list(responses)
        self.before_mark = before_mark
        self.calls = []
        self.marks = 0
        self.instances = 0

    def __call__(self, provider, on_write):
        self.instances += 1
        ledger = self

        class FencedFixtureTransport:
            marked = False

            def mark_write(self):
                if ledger.before_mark:
                    ledger.before_mark(ledger)
                on_write()
                ledger.marks += 1
                self.marked = True

            def dispatch(self, kind, method, url, **kwargs):
                if method not in ('GET', 'HEAD') and not self.marked:
                    raise AssertionError('Adapter dispatched a write without a current durable fence')
                self.marked = False
                ledger.calls.append({'provider': provider, 'kind': kind, 'method': method, 'url': url, **kwargs})
                if not ledger.responses:
                    raise AssertionError('Unexpected provider request')
                result = ledger.responses.pop(0)
                if isinstance(result, Exception):
                    raise result
                return result

            def json(self, method, url, **kwargs):
                return self.dispatch('json', method, url, **kwargs)

            def upload(self, method, url, path, **kwargs):
                return self.dispatch('upload', method, url, bytes=Path(path).read_bytes(), **kwargs)

        return FencedFixtureTransport()


class PublishingV21(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        environment = mock.patch.dict(os.environ, {
            'DATABASE_URL': '', 'STUDIO_STATE': str(self.root), 'STUDIO_ENV': 'development',
            'BILLING_MODE': 'sandbox', 'STORAGE_DRIVER': 'local', 'MAIL_MODE': 'file',
            'PUBLISH_WORKER': '0', 'ENABLE_LIVE_PUBLISH': '1', 'PUBLISH_LEASE_SECONDS': '90',
            'SOCIAL_TOKEN_KEY': Fernet.generate_key().decode(), 'META_API_VERSION': 'v27.0',
            'LINKEDIN_API_VERSION': '202610',
        })
        environment.start()
        self.addCleanup(environment.stop)
        for name, value in [('DB', self.root / 'queue.sqlite'), ('STATE', self.root)]:
            patcher = mock.patch.object(gateway, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        network = mock.patch('socket.create_connection', side_effect=AssertionError('Real provider networking is forbidden'))
        self.network = network.start()
        self.addCleanup(network.stop)
        self.addCleanup(lambda: self.assertEqual(self.network.call_count, 0, 'A real network call was attempted'))
        warnings = mock.patch.object(publishing.LOG, 'warning')
        warnings.start()
        self.addCleanup(warnings.stop)
        gateway.init_all()
        self.db = gateway.db
        self.owner = gateway.register('owner@example.test', 'a-long-fixture-password')
        self.uid = workspaces.create(self.db, self.owner, 'Publishing test workspace')['id']
        self.pid = uuid.uuid4().hex
        self.path = self.root / self.uid / 'projects' / self.pid / 'video.mp4'
        self.path.parent.mkdir(parents=True)
        self.original_bytes = b'approved-fixture-video-' * 4096
        self.path.write_bytes(self.original_bytes)
        inspector = mock.patch.object(publishing, 'media_info', side_effect=self.inspect)
        inspector.start()
        self.addCleanup(inspector.stop)
        # This suite checks queue state and exact file bytes, not transcoding.
        # Real media normalization has its own FFmpeg integration regression.
        normalizer = mock.patch.object(publishing, 'optimize', side_effect=shutil.copyfile)
        self.normalizer = normalizer.start()
        self.addCleanup(normalizer.stop)
        self.targets = {}
        for provider in ('facebook', 'instagram', 'linkedin', 'youtube'):
            self.targets[provider] = self.seed_target(provider)

    def inspect(self, path):
        return {'format': 'mp4', 'size': Path(path).stat().st_size, 'duration': 8.0, 'width': 1080,
                'height': 1920, 'fps': 30.0, 'video_codec': 'h264', 'audio_codec': 'aac',
                'pixel_format': 'yuv420p', 'field_order': 'progressive', 'audio_sample_rate': 48000,
                'audio_channels': 2, 'audio_profile': 'LC', 'audio_bit_rate': 192000}

    def member(self, role):
        uid = gateway.register(role + '-' + uuid.uuid4().hex[:8] + '@example.test', 'a-long-fixture-password')
        with self.db() as connection:
            connection.execute('INSERT INTO workspace_members VALUES(?,?,?,?)', (self.uid, uid, role, int(time.time())))
        return uid

    def seed_target(self, provider, external=None, workspace=None):
        workspace = workspace or self.uid
        defaults = {'facebook': '12001', 'instagram': '17840001', 'linkedin': 'TestMember_01',
                    'youtube': 'UC' + 'A' * 22}
        external = external or defaults[provider]
        details = {'facebook': {'id': external, 'kind': 'page'},
                   'instagram': {'id': external, 'kind': 'instagram', 'page_id': '12001', 'login': 'facebook'},
                   'linkedin': {'id': external, 'kind': 'person', 'author': 'urn:li:person:' + external},
                   'youtube': {'id': external, 'kind': 'channel'}}[provider]
        target_id = uuid.uuid4().hex
        now = int(time.time())
        token = social.vault().encrypt(json.dumps({'access_token': TOKEN}).encode())
        secret = social.vault().encrypt(json.dumps({'access_token': PAGE_TOKEN}).encode()) if provider in ('facebook', 'instagram') else b''
        with self.db() as connection:
            connection.execute('BEGIN IMMEDIATE')
            connection.execute('INSERT INTO social_connections VALUES(?,?,?,?) ON CONFLICT(uid,provider) DO NOTHING',
                               (workspace, provider, token, now))
            generation = social._generation(connection, workspace, provider)
            connection.execute('INSERT INTO social_targets VALUES(?,?,?,?,?,?,?,?,?)',
                (target_id, workspace, provider, external, provider + ' fixture destination', json.dumps(details), secret, generation, now))
        return target_id

    def request(self, provider='facebook', **changes):
        metadata = dict(TEXT)
        if provider == 'linkedin':
            metadata.pop('is_ai_generated')
            metadata['visibility'] = 'PUBLIC'
        if provider == 'youtube':
            metadata.pop('is_ai_generated')
            metadata.update(visibility='private', made_for_kids=False, contains_synthetic_media=True)
        value = {'project': self.pid, 'providers': [provider], 'metadata': {provider: metadata},
                 'targets': {provider: self.targets[provider]}, 'mode': 'now', 'consent': True}
        value.update(changes)
        return value

    def create(self, provider='facebook', actor=None, **changes):
        return publishing.create(self.db, self.root, self.uid, self.request(provider, **changes), actor=actor or self.owner)[0]

    def job(self, jid):
        return next(item for item in publishing.list_jobs(self.db, self.uid) if item['id'] == jid)

    def delivery(self, jid):
        with self.db() as connection:
            row = connection.execute('''SELECT checkpoint,remote_id,lease,lease_until,external_write,poll_errors,next_poll,created,safe_retry
                FROM publish_delivery WHERE job=?''', (jid,)).fetchone()
        return dict(zip(('checkpoint', 'remote_id', 'lease', 'lease_until', 'external_write', 'poll_errors', 'next_poll', 'created', 'safe_retry'), row))

    def settings(self, jid):
        with self.db() as connection:
            row = connection.execute('SELECT settings,approved_by,approved_at,approval_hash FROM publish_options WHERE job=?', (jid,)).fetchone()
        return json.loads(row[0]), row[1], row[2], row[3]

    def due_poll(self, jid):
        with self.db() as connection:
            connection.execute('UPDATE publish_delivery SET next_poll=0 WHERE job=?', (jid,))

    def run_job(self, ledger):
        return publishing.run_one(self.db, self.root, transport_factory=ledger)

    def facebook_success(self, *later, **options):
        return ProviderLedger(reply(FACEBOOK_OPEN), reply({'success': True}), reply({'success': True}), *later, **options)

    def test_explicit_consent_and_current_destination_are_required(self):
        for consent in (None, False, 'true'):
            with self.subTest(consent=consent), self.assertRaises(ValueError):
                self.create(consent=consent)
        other_workspace = workspaces.create(self.db, self.owner, 'Other workspace')['id']
        foreign = self.seed_target('facebook', workspace=other_workspace)
        with self.assertRaises(ValueError):
            self.create(targets={'facebook': foreign})
        with self.assertRaises(ValueError):
            self.create(targets={})
        with self.db() as connection:
            connection.execute('UPDATE social_targets SET verified_at=? WHERE id=?',
                               (int(time.time()) - social.TARGET_TTL - 1, self.targets['facebook']))
        with self.assertRaises(ValueError):
            self.create()
        self.assertEqual(publishing.list_jobs(self.db, self.uid), [])

    def test_draft_can_be_prepared_without_live_access_or_approval(self):
        social.disconnect(self.db, self.uid, 'facebook')
        with mock.patch.dict(os.environ, {'ENABLE_LIVE_PUBLISH': '0'}):
            jid = publishing.create(self.db, self.root, self.uid,
                self.request(mode='draft', consent=False, targets={}), actor=None)[0]
        self.assertEqual(self.job(jid)['status'], 'draft')
        settings, actor, approved, digest = self.settings(jid)
        self.assertEqual((actor, approved, digest), ('', 0, ''))
        self.assertIsNone(settings['target_id'])
        ledger = ProviderLedger()
        self.assertFalse(self.run_job(ledger))
        self.assertEqual(ledger.calls, [])

    def test_only_current_owner_or_admin_can_approve(self):
        admin, editor = self.member('admin'), self.member('editor')
        owner_job = self.create()
        admin_job = self.create(actor=admin)
        with self.assertRaises(ProviderError):
            self.create(actor=editor)
        with self.assertRaises(ProviderError):
            publishing.create(self.db, self.root, self.uid, self.request(), actor=None)
        self.assertEqual(self.job(owner_job)['approved_by'], self.owner)
        self.assertEqual(self.job(admin_job)['approved_by'], admin)
        self.assertEqual(len(publishing.list_jobs(self.db, self.uid)), 2)

    def test_idempotency_key_is_atomic_for_multiple_platform_jobs(self):
        request = self.request(providers=['facebook', 'instagram'],
            metadata={'facebook': dict(TEXT), 'instagram': dict(TEXT)},
            targets={p: self.targets[p] for p in ('facebook', 'instagram')})
        def create():
            return publishing.create(self.db, self.root, self.uid, copy.deepcopy(request), actor=self.owner,
                                     idempotency_key='multi-platform-request-0001')
        with ThreadPoolExecutor(max_workers=2) as executor:
            first, second = list(executor.map(lambda _: create(), range(2)))
        self.assertEqual(first, second)
        self.assertEqual(len(first), 2)
        self.assertEqual(len(publishing.list_jobs(self.db, self.uid)), 2)
        changed = copy.deepcopy(request)
        changed['metadata']['facebook']['title'] = 'A different approved video'
        with self.assertRaises(ValueError):
            publishing.create(self.db, self.root, self.uid, changed, actor=self.owner,
                              idempotency_key='multi-platform-request-0001')

    def test_modified_approved_metadata_or_settings_require_review(self):
        for field in ('metadata', 'settings'):
            jid = self.create()
            with self.db() as connection:
                if field == 'metadata':
                    connection.execute('UPDATE publish_jobs SET metadata=? WHERE id=?',
                                       (json.dumps({**TEXT, 'title': 'Changed without approval'}), jid))
                else:
                    settings, _, _, _ = self.settings(jid)
                    settings['metadata']['title'] = 'Changed without approval'
                    connection.execute('UPDATE publish_options SET settings=? WHERE job=?', (json.dumps(settings), jid))
            ledger = ProviderLedger()
            with self.subTest(field=field):
                self.assertTrue(self.run_job(ledger))
                self.assertEqual(self.job(jid)['status'], 'review')
                self.assertFalse(self.job(jid)['safe_retry'])
                self.assertEqual(ledger.calls, [])

    def test_same_size_file_change_after_approval_blocks_dispatch(self):
        jid = self.create()
        self.path.write_bytes(b'X' * len(self.original_bytes))
        ledger = ProviderLedger()
        self.assertTrue(self.run_job(ledger))
        self.assertEqual(self.job(jid)['status'], 'failed')
        self.assertTrue(self.job(jid)['safe_retry'])
        self.assertIn('changed after approval', self.job(jid)['detail'])
        self.assertEqual(ledger.calls, [])

    def test_source_replacement_during_snapshot_copy_cannot_upload_unapproved_bytes(self):
        jid = self.create()
        original_copy = shutil.copyfile
        replaced = []
        def replace_then_copy(source, destination, *args, **kwargs):
            if Path(source) == self.path and not replaced:
                self.path.write_bytes(b'Y' * len(self.original_bytes))
                replaced.append(True)
            return original_copy(source, destination, *args, **kwargs)
        ledger = self.facebook_success()
        with mock.patch.object(publishing.shutil, 'copyfile', side_effect=replace_then_copy):
            self.assertTrue(self.run_job(ledger))
        self.assertTrue(replaced)
        self.assertEqual(ledger.calls, [])
        self.assertEqual(self.job(jid)['status'], 'failed')
        self.assertIn('changed after approval', self.job(jid)['detail'])

    def test_private_verified_snapshot_survives_later_source_replacement(self):
        jid = self.create()
        replaced = []
        def inspect_and_replace(path):
            if Path(path) != self.path and not replaced:
                self.path.write_bytes(b'Z' * len(self.original_bytes))
                replaced.append(True)
            return self.inspect(path)
        ledger = self.facebook_success()
        with mock.patch.object(publishing, 'media_info', side_effect=inspect_and_replace):
            self.run_job(ledger)
        uploaded = next(call['bytes'] for call in ledger.calls if call['kind'] == 'upload')
        self.assertEqual(uploaded, self.original_bytes)
        self.assertEqual(self.job(jid)['status'], 'processing')

    def test_cancelled_queued_job_never_dispatches(self):
        jid = self.create()
        publishing.action(self.db, self.uid, jid, 'cancel')
        ledger = ProviderLedger()
        self.assertFalse(self.run_job(ledger))
        self.assertEqual(self.job(jid)['status'], 'cancelled')
        self.assertEqual(ledger.calls, [])

    def test_draft_edits_require_current_revision_and_clear_approval(self):
        jid = self.create(mode='draft')
        revision = self.job(jid)['revision']
        changed = {**TEXT, 'title': 'Edited draft'}
        publishing.edit_draft(self.db, self.uid, jid,
            {'metadata': changed, 'target_id': self.targets['facebook'], 'revision': revision})
        with self.assertRaises(ValueError):
            publishing.edit_draft(self.db, self.uid, jid,
                {'metadata': TEXT, 'target_id': self.targets['facebook'], 'revision': revision})
        self.assertEqual(json.loads(self.job(jid)['metadata'])['title'], 'Edited draft')
        self.assertEqual(self.settings(jid)[1:], ('', 0, ''))
        approved = self.create()
        with self.assertRaises(ValueError):
            publishing.edit_draft(self.db, self.uid, approved,
                {'metadata': changed, 'target_id': self.targets['facebook'], 'revision': self.job(approved)['revision']})

    def test_submit_requires_fresh_consent_and_preserves_schedule(self):
        jid = self.create(mode='draft')
        with self.assertRaises(ValueError):
            publishing.action(self.db, self.uid, jid, 'submit', self.root, self.owner, {'consent': False})
        due = int(time.time()) + 3600
        publishing.action(self.db, self.uid, jid, 'submit', self.root, self.owner, {'consent': True, 'due': due})
        item = self.job(jid)
        self.assertEqual((item['status'], item['due'], item['approved_by']), ('queued', due, self.owner))
        self.assertTrue(self.settings(jid)[3])
        self.assertFalse(self.run_job(ProviderLedger()))

    def test_submit_cannot_overwrite_concurrent_destination_only_edit(self):
        jid = self.create(mode='draft')
        second = self.seed_target('facebook', external='12002')
        original_preflight = publishing.preflight
        def preflight_then_edit(*args, **kwargs):
            result = original_preflight(*args, **kwargs)
            publishing.edit_draft(self.db, self.uid, jid,
                {'metadata': TEXT, 'target_id': second, 'revision': self.job(jid)['revision']})
            return result
        with mock.patch.object(publishing, 'preflight', side_effect=preflight_then_edit), self.assertRaises(ValueError):
            publishing.action(self.db, self.uid, jid, 'submit', self.root, self.owner, {'consent': True})
        self.assertEqual(self.job(jid)['status'], 'draft')
        self.assertEqual(self.settings(jid)[0]['target_id'], second)

    def test_rescheduling_is_atomic_and_only_for_approved_queued_jobs(self):
        queued, draft = self.create(), self.create(mode='draft')
        original_due = self.job(queued)['due']
        due = int(time.time()) + 3600
        with self.assertRaises(ValueError):
            publishing.reschedule(self.db, self.uid, [queued, draft], due)
        self.assertEqual(self.job(queued)['due'], original_due)
        publishing.reschedule(self.db, self.uid, [queued], due)
        self.assertEqual(self.job(queued)['due'], due)
        with self.assertRaises(ValueError):
            publishing.reschedule(self.db, self.uid, [draft], due)
        with self.assertRaises(ValueError):
            publishing.reschedule(self.db, self.uid, [queued], int(time.time()) - 1)

    def test_single_claim_and_stale_lease_cannot_write_or_finish(self):
        jid = self.create()
        with ThreadPoolExecutor(max_workers=2) as executor:
            claims = list(executor.map(lambda _: publishing._claim(self.db), range(2)))
        active = [claim for claim in claims if claim]
        self.assertEqual(len(active), 1)
        stale = active[0]
        with self.db() as connection:
            connection.execute('UPDATE publish_delivery SET lease_until=? WHERE job=?', (time.time() - 1, jid))
        replacement = publishing._claim(self.db)
        self.assertEqual(replacement['id'], jid)
        self.assertNotEqual(replacement['lease'], stale['lease'])
        with self.assertRaises(ProviderError):
            publishing._mark_write(self.db, stale)
        self.assertFalse(publishing._finish(self.db, stale, 'published', 'Stale worker result', url='https://www.facebook.com/reel/99001/'))
        self.assertEqual(self.delivery(jid)['lease'], replacement['lease'])
        self.assertEqual(self.job(jid)['status'], 'uploading')

    def test_expired_lease_after_possible_write_moves_to_review(self):
        jid = self.create()
        claim = publishing._claim(self.db)
        publishing._mark_write(self.db, claim)
        with self.db() as connection:
            connection.execute('UPDATE publish_delivery SET lease_until=? WHERE job=?', (time.time() - 1, jid))
        self.assertIsNone(publishing._claim(self.db))
        self.assertEqual(self.job(jid)['status'], 'review')
        self.assertFalse(self.job(jid)['safe_retry'])
        with self.assertRaises(ValueError):
            publishing.action(self.db, self.uid, jid, 'retry', self.root, self.owner, {'consent': True})

    def test_revoked_approver_is_rechecked_at_claim_and_immediately_before_write(self):
        admin = self.member('admin')
        first = self.create(actor=admin)
        workspaces.update_member(self.db, self.owner, self.uid, admin, 'editor')
        ledger = ProviderLedger()
        self.run_job(ledger)
        self.assertEqual(self.job(first)['status'], 'review')
        self.assertEqual(ledger.calls, [])
        workspaces.update_member(self.db, self.owner, self.uid, admin, 'admin')
        second = self.create(actor=admin)
        revoked = []
        def revoke_before_effect(_):
            if not revoked:
                workspaces.update_member(self.db, self.owner, self.uid, admin, 'editor')
                revoked.append(True)
        ledger = ProviderLedger(before_mark=revoke_before_effect)
        self.run_job(ledger)
        self.assertEqual(ledger.calls, [])
        self.assertEqual(self.job(second)['status'], 'failed')
        self.assertTrue(self.job(second)['safe_retry'])

    def test_disconnect_between_remote_steps_fences_later_writes(self):
        jid = self.create()
        def disconnect_after_start(ledger):
            if len(ledger.calls) == 1:
                social.disconnect(self.db, self.uid, 'facebook')
        ledger = ProviderLedger(reply(FACEBOOK_OPEN), before_mark=disconnect_after_start)
        self.run_job(ledger)
        self.assertEqual(len(ledger.calls), 1)
        self.assertEqual(self.job(jid)['status'], 'review')
        self.assertFalse(self.job(jid)['safe_retry'])

    def test_facebook_upload_checkpoint_and_status_poll_are_durable(self):
        jid = self.create()
        ledger = self.facebook_success(reply(FACEBOOK_PUBLISHED))
        self.assertTrue(self.run_job(ledger))
        self.assertEqual(self.job(jid)['status'], 'processing')
        self.assertEqual(self.job(jid)['url'], '')
        row = self.delivery(jid)
        checkpoint = json.loads(social.vault().decrypt(bytes(row['checkpoint'])))
        self.assertEqual(checkpoint['remote_id'], '99001')
        self.assertNotIn(b'99001', bytes(row['checkpoint']))
        self.assertNotIn(TOKEN, json.dumps(checkpoint))
        self.assertEqual(row['lease'], '')
        self.assertFalse(self.run_job(ledger))
        self.due_poll(jid)
        self.assertTrue(self.run_job(ledger))
        self.assertEqual(self.job(jid)['status'], 'published')
        self.assertEqual(self.job(jid)['url'], 'https://www.facebook.com/reel/99001/')
        self.assertEqual([call['method'] for call in ledger.calls], ['POST', 'POST', 'POST', 'GET'])
        self.assertEqual(self.job(jid)['attempts'], 2)
        self.assertFalse(self.run_job(ledger))

    def test_meta_always_normalizes_even_when_generic_codecs_already_match(self):
        for provider in ('facebook', 'instagram'):
            self.normalizer.reset_mock()
            jid = self.create(provider)
            ledger = self.facebook_success() if provider == 'facebook' else ProviderLedger(reply(INSTAGRAM_OPEN), reply({'success': True}))
            self.run_job(ledger)
            with self.subTest(provider=provider):
                self.normalizer.assert_called_once()
                self.assertEqual(self.job(jid)['status'], 'processing')

    def test_compatible_non_meta_video_keeps_fast_path(self):
        jid = self.create('youtube')
        ledger = ProviderLedger(
            reply({'items': [{'id': 'UC' + 'A' * 22}]}),
            {'status': 200, 'headers': {'location': 'https://www.googleapis.com/upload/youtube/v3/videos?upload_id=fixture'}, 'data': {}},
            reply({'id': 'SimVideo001', 'snippet': {'channelId': 'UC' + 'A' * 22}}))
        self.run_job(ledger)
        self.assertEqual(self.job(jid)['status'], 'processing')
        self.normalizer.assert_not_called()

    def test_instagram_acknowledged_media_id_survives_until_permalink_poll(self):
        jid = self.create('instagram')
        ledger = ProviderLedger(reply(INSTAGRAM_OPEN), reply({'success': True}), reply({'status_code': 'FINISHED'}),
            reply({'id': '77001'}), reply({'id': '77001', 'media_product_type': 'REELS',
                                         'permalink': 'https://www.instagram.com/reel/AbC12_x/'}))
        self.run_job(ledger)
        self.due_poll(jid)
        self.run_job(ledger)
        checkpoint = json.loads(social.vault().decrypt(bytes(self.delivery(jid)['checkpoint'])))
        self.assertEqual((checkpoint['phase'], checkpoint['media_id']), ('media', '77001'))
        self.assertEqual(self.job(jid)['remote_id'], '77001')
        self.assertEqual(self.job(jid)['status'], 'processing')
        self.assertEqual(len(ledger.calls), 4)
        self.due_poll(jid)
        self.run_job(ledger)
        self.assertEqual(self.job(jid)['status'], 'published')
        self.assertEqual(self.job(jid)['url'], 'https://www.instagram.com/reel/AbC12_x/')
        self.assertEqual(sum(call['url'].endswith('/media_publish') for call in ledger.calls), 1)

    def test_ambiguous_write_enters_review_and_cannot_be_automatically_retried(self):
        jid = self.create()
        ledger = ProviderLedger(reply(FACEBOOK_OPEN), ProviderTransportError('Fixture connection failed.', uncertain=True))
        self.run_job(ledger)
        self.assertEqual(self.job(jid)['status'], 'review')
        self.assertFalse(self.job(jid)['safe_retry'])
        self.assertFalse(self.run_job(ledger))
        with self.assertRaises(ValueError):
            publishing.action(self.db, self.uid, jid, 'retry', self.root, self.owner, {'consent': True})
        self.assertEqual(len(ledger.calls), 2)

    def test_read_only_poll_retries_back_off_and_then_require_review(self):
        jid = self.create()
        failures = [ProviderTransportError('Fixture status request failed.', status=503, uncertain=False) for _ in range(6)]
        ledger = self.facebook_success(*failures)
        self.run_job(ledger)
        saved = bytes(self.delivery(jid)['checkpoint'])
        for attempt in range(1, 7):
            self.due_poll(jid)
            before = int(time.time())
            self.run_job(ledger)
            row = self.delivery(jid)
            self.assertEqual(bytes(row['checkpoint']), saved)
            if attempt <= 5:
                self.assertEqual(self.job(jid)['status'], 'processing')
                self.assertEqual(row['poll_errors'], attempt)
                self.assertGreaterEqual(row['next_poll'], before + min(900, 15 * 2 ** attempt))
                self.assertFalse(self.run_job(ledger))
            else:
                self.assertEqual(self.job(jid)['status'], 'review')
                self.assertFalse(self.job(jid)['safe_retry'])
        self.assertEqual(sum(call['method'] == 'POST' for call in ledger.calls), 3)
        self.assertEqual(sum(call['method'] == 'GET' for call in ledger.calls), 6)

    def test_safe_preparation_failure_requires_explicit_reapproval(self):
        jid = self.create()
        ledger = self.facebook_success()
        with mock.patch.object(publishing, 'media_info', side_effect=ProviderError('Fixture media could not be inspected.')):
            self.run_job(ledger)
        self.assertEqual(self.job(jid)['status'], 'failed')
        self.assertTrue(self.job(jid)['safe_retry'])
        self.assertEqual(ledger.calls, [])
        with self.assertRaises(ValueError):
            publishing.action(self.db, self.uid, jid, 'retry', self.root, self.owner, {'consent': False})
        publishing.action(self.db, self.uid, jid, 'retry', self.root, self.owner, {'consent': True})
        self.assertEqual(self.job(jid)['status'], 'queued')
        self.run_job(ledger)
        self.assertEqual(self.job(jid)['status'], 'processing')

    def test_live_switch_prevents_new_approval_and_later_remote_writes(self):
        jid = self.create()
        with mock.patch.dict(os.environ, {'ENABLE_LIVE_PUBLISH': '0'}):
            with self.assertRaises(ValueError):
                self.create()
            ledger = ProviderLedger()
            self.run_job(ledger)
            self.assertEqual(ledger.calls, [])
            self.assertEqual(self.job(jid)['status'], 'failed')
        second = self.create()
        def disable_after_first_effect(ledger):
            if len(ledger.calls) == 1:
                os.environ['ENABLE_LIVE_PUBLISH'] = '0'
        ledger = ProviderLedger(reply(FACEBOOK_OPEN), before_mark=disable_after_first_effect)
        self.run_job(ledger)
        self.assertEqual(len(ledger.calls), 1)
        self.assertEqual(self.job(second)['status'], 'review')
        self.assertFalse(self.job(second)['safe_retry'])

    def test_old_scheduled_job_starts_processing_deadline_at_dispatch(self):
        jid = self.create()
        with self.db() as connection:
            connection.execute('UPDATE publish_delivery SET created=? WHERE job=?', (int(time.time()) - 3 * 86400, jid))
        ledger = self.facebook_success(reply(FACEBOOK_PUBLISHED))
        self.run_job(ledger)
        self.assertEqual(self.job(jid)['status'], 'processing')
        self.assertGreater(self.delivery(jid)['created'], int(time.time()) - 30)
        self.due_poll(jid)
        self.run_job(ledger)
        self.assertEqual(self.job(jid)['status'], 'published')

    def test_legacy_unapproved_queue_row_cannot_dispatch(self):
        jid = uuid.uuid4().hex
        with self.db() as connection:
            connection.execute('INSERT INTO publish_jobs VALUES(?,?,?,?,?,?,?,?)',
                (jid, self.uid, self.pid, 'facebook', json.dumps(TEXT), int(time.time()) - 1, 'queued', ''))
        ledger = ProviderLedger()
        self.assertTrue(self.run_job(ledger))
        self.assertEqual(self.job(jid)['status'], 'review')
        self.assertEqual(ledger.calls, [])

    def test_current_provider_metadata_normalization_is_idempotent(self):
        for provider in ('facebook', 'instagram', 'linkedin', 'youtube'):
            request = self.request(provider)
            target = social.destination(self.db, self.uid, provider, self.targets[provider])
            first = publishing._invoke(provider, 'preflight', request['metadata'][provider], target, self.inspect(self.path))
            second = publishing._invoke(provider, 'preflight', json.loads(json.dumps(first)), target, self.inspect(self.path))
            with self.subTest(provider=provider):
                self.assertEqual(first, second)

    def test_untrusted_adapter_post_url_is_held_for_review(self):
        jid = self.create()
        ledger = self.facebook_success()
        self.run_job(ledger)
        self.due_poll(jid)
        def malicious_link(provider, checkpoint, target, token, transport):
            return {'state': 'published', 'checkpoint': checkpoint, 'remote_id': '99001',
                    'url': 'https://attacker.invalid/reel/99001/', 'detail': 'Provider completed.'}
        with mock.patch.object(publishing.providers_meta, 'poll', side_effect=malicious_link):
            self.run_job(ledger)
        self.assertEqual(self.job(jid)['status'], 'review')
        self.assertEqual(self.job(jid)['url'], '')


if __name__ == '__main__':
    unittest.main()
