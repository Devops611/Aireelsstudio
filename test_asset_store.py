"""S3 contract tests with an in-memory provider double; no live bucket is used."""
import hashlib
import json
import os
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

import asset_store
import billing
import database
import projects
import render_queue


class MemoryS3:
    def __init__(self, fail=False, corrupt=False):
        self.objects = {}
        self.uploads = []
        self.signed = []
        self.fail = fail
        self.corrupt = corrupt

    def upload_file(self, path, bucket, key, ExtraArgs):
        if self.fail:
            raise OSError('Simulated object storage outage')
        data = Path(path).read_bytes()
        self.objects[(bucket, key)] = dict(data=data, options=ExtraArgs)
        self.uploads.append((bucket, key, ExtraArgs))

    def head_object(self, Bucket, Key):
        item = self.objects[(Bucket, Key)]
        return dict(ContentLength=len(item['data']) + (1 if self.corrupt else 0),
                    Metadata=item['options']['Metadata'])

    def generate_presigned_url(self, operation, Params, ExpiresIn, HttpMethod):
        self.signed.append((operation, Params, ExpiresIn, HttpMethod))
        return 'https://private.example.test/signed-artifact'


class AssetStorageTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.env = patch.dict(os.environ, {'DATABASE_URL': '', 'BILLING_MODE': 'sandbox',
                                         'STORAGE_DRIVER': 's3', 'S3_BUCKET': 'studio-test-private'})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.db = lambda: database.connect(self.root/'accounts.sqlite')
        database.configure(self.db)
        billing.init(self.db)
        render_queue.init(self.db)
        asset_store.init(self.db)
        self.uid, self.other = uuid.uuid4().hex, uuid.uuid4().hex
        self.project = projects.submit(self.db, self.root, self.uid,
                                       {'script': 'An archive fixture.', 'style': 'minimal'})
        self.pid = self.project['id']
        self.folder = projects.workspace(self.root, self.uid)/'projects'/self.pid

    def complete(self):
        job = render_queue.claim(self.db, 'archive-test-worker')
        folder = render_queue.attempt_directory(self.root, self.uid, self.pid, job['lease_token'])
        folder.mkdir(parents=True)
        for name in render_queue.ASSETS:
            (folder/name).write_bytes(b'artifact fixture: '+name.encode())
        render_queue.complete(self.db, self.pid, job['lease_token'],
                              {'attempt_dir': str(folder), 'actual_durations': [1.0]}, self.root)

    def account(self):
        return billing.account(self.db, self.uid)

    def test_incomplete_and_cross_account_projects_are_rejected(self):
        with patch('asset_store.client') as api:
            with self.assertRaisesRegex(ValueError, 'completed'):
                asset_store.sync_project(self.db, self.root, self.uid, self.pid)
            self.complete()
            with self.assertRaises(ValueError):
                asset_store.sync_project(self.db, self.root, self.other, self.pid)
            with self.assertRaises(ValueError):
                asset_store.download_url(self.db, self.root, self.other, self.pid, 'video.mp4')
            with self.assertRaises(ValueError):
                asset_store.download_url(self.db, self.root, self.uid, self.pid, '../accounts.sqlite')
            api.assert_not_called()

    def test_archive_is_private_scoped_and_idempotent(self):
        self.complete()
        api = MemoryS3()
        with patch('asset_store.client', return_value=api):
            self.assertEqual(asset_store.sync_project(self.db, self.root, self.uid, self.pid)['uploaded'], 4)
            self.assertEqual(asset_store.sync_project(self.db, self.root, self.uid, self.pid)['uploaded'], 0)
        self.assertEqual(len(api.uploads), 4)
        for bucket, key, options in api.uploads:
            self.assertEqual(bucket, 'studio-test-private')
            self.assertTrue(key.startswith('reels/'+self.uid+'/'+self.pid+'/'))
            self.assertEqual(options['ServerSideEncryption'], 'AES256')
            self.assertNotIn('ACL', options)
            data = api.objects[(bucket, key)]['data']
            self.assertEqual(options['Metadata']['sha256'], hashlib.sha256(data).hexdigest())
        self.assertEqual(asset_store.summary(self.db, self.uid)['artifacts']['archived']['count'], 4)
        self.assertEqual(asset_store.summary(self.db, self.other)['artifacts'], {})
        self.assertEqual(self.account()['used'], 1)
        self.assertTrue((self.folder/'video.mp4').is_file())

    def test_failed_upload_retains_ready_video_and_no_extra_charge(self):
        self.complete()
        with patch('asset_store.client', return_value=MemoryS3(fail=True)):
            with self.assertRaises(OSError):
                asset_store.sync_project(self.db, self.root, self.uid, self.pid)
        self.assertTrue(projects.ready(self.db, self.root, self.uid, self.pid))
        self.assertTrue((self.folder/'video.mp4').is_file())
        self.assertEqual(self.account()['used'], 1)
        self.assertEqual(self.account()['reserved'], 0)
        self.assertEqual(asset_store.summary(self.db, self.uid)['artifacts']['failed']['count'], 1)
        with patch('asset_store.client', return_value=MemoryS3()) as api:
            self.assertIsNone(asset_store.download_url(self.db, self.root, self.uid, self.pid, 'video.mp4'))
            api.assert_not_called()
            self.assertEqual(asset_store.sync_project(self.db, self.root, self.uid, self.pid)['uploaded'], 4)
        self.assertEqual(self.account()['used'], 1)

    def test_verification_failure_does_not_publish_download_url(self):
        self.complete()
        api = MemoryS3(corrupt=True)
        with patch('asset_store.client', return_value=api):
            with self.assertRaisesRegex(RuntimeError, 'verification'):
                asset_store.sync_project(self.db, self.root, self.uid, self.pid)
            self.assertIsNone(asset_store.download_url(self.db, self.root, self.uid, self.pid, 'video.mp4'))
        self.assertTrue(projects.ready(self.db, self.root, self.uid, self.pid))
        self.assertEqual(self.account()['used'], 1)

    def test_archive_fallback_uses_database_ownership_after_local_loss(self):
        self.complete()
        api = MemoryS3()
        with patch('asset_store.client', return_value=api):
            asset_store.sync_project(self.db, self.root, self.uid, self.pid)
            (self.folder/'video.mp4').unlink()
            (self.folder/'project.json').unlink()
            url = asset_store.download_url(self.db, self.root, self.uid, self.pid, 'video.mp4')
        self.assertEqual(url, 'https://private.example.test/signed-artifact')
        operation, params, ttl, method = api.signed[0]
        self.assertEqual(operation, 'get_object')
        self.assertEqual(params['Bucket'], 'studio-test-private')
        self.assertIn('/'+self.uid+'/'+self.pid+'/', params['Key'])
        self.assertEqual(ttl, 60)
        self.assertEqual(method, 'GET')

    def test_changed_artifact_gets_new_immutable_key(self):
        self.complete()
        api = MemoryS3()
        with patch('asset_store.client', return_value=api):
            asset_store.sync_project(self.db, self.root, self.uid, self.pid)
            old_keys = set(api.objects)
            (self.folder/'captions.srt').write_bytes(b'An amended caption file')
            self.assertEqual(asset_store.sync_project(self.db, self.root, self.uid, self.pid)['uploaded'], 1)
        self.assertEqual(len(api.objects), 5)
        self.assertTrue(old_keys.issubset(api.objects))

    def test_local_driver_does_not_contact_s3(self):
        self.complete()
        with patch.dict(os.environ, {'STORAGE_DRIVER': 'local'}), patch('asset_store.client') as api:
            result = asset_store.sync_project(self.db, self.root, self.uid, self.pid)
            self.assertEqual(result, {'driver': 'local', 'uploaded': 0})
            self.assertIsNone(asset_store.download_url(self.db, self.root, self.uid, self.pid, 'video.mp4'))
            api.assert_not_called()


if __name__ == '__main__':
    unittest.main()
