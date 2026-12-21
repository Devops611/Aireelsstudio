"""Workbench routes against the real gateway with provider calls forbidden.

The PNG is a small, locally encoded real image for upload and byte-range tests.
These tests do not represent browser layout review or a full video render.
"""
import hashlib
import http.client
import json
import struct
import unittest
from urllib.parse import quote
import zlib

import test_v20_http as prior_http


def png_fixture(width=72, height=128):
    def chunk(kind, value):
        data = kind + value
        return struct.pack('!I', len(value)) + data + struct.pack('!I', zlib.crc32(data) & 0xffffffff)
    pixels = b''.join(b'\x00' + bytes((20, 120, 80)) * width for _ in range(height))
    return (b'\x89PNG\r\n\x1a\n'
            + chunk(b'IHDR', struct.pack('!IIBBBBB', width, height, 8, 2, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(pixels)) + chunk(b'IEND', b''))


def draft_request(title='My unfinished story'):
    return {'document': {'settings': {'title': title,
                                      'script': 'A newer full script.\nবাংলা গল্প।',
                                      'target_seconds': 240, 'pacing_mode': 'natural'},
                         'scenes': [{'narration': 'This card is still being edited.',
                                     'visual_kind': 'voice', 'headline': 'Every word',
                                     'style_recipe_id': 603, 'style_recipe_mode': 'reference'},
                                    {'narration': ''}]}}


class WorkbenchHTTP(unittest.TestCase):
    def setUp(self):
        # Compose the harness so its existing tests are not collected again.
        self.h = prior_http.V20HTTP(methodName='runTest')
        self.h.setUp()
        self.addCleanup(self.h.doCleanups)
        self.addCleanup(self.h.tearDown)
        self.owner = self.h.register('workbench-owner', verified=True)

    def request(self, status, path, payload=None, **options):
        options.setdefault('user', self.owner)
        return self.h.expect(status, path, payload, **options)

    def raw_call(self, path, data=None, *, user=None, workspace=None, method=None, headers=None):
        request_headers = {'Origin': self.h.origin, 'Content-Type': 'application/octet-stream'}
        if user:
            request_headers['Cookie'] = user['cookie']
        if workspace:
            request_headers['X-Workspace-ID'] = workspace
        request_headers.update(headers or {})
        connection = http.client.HTTPConnection('127.0.0.1', self.h.port, timeout=20)
        try:
            connection.request(method or ('GET' if data is None else 'POST'), path,
                               body=data, headers=request_headers)
            response = connection.getresponse()
            raw = response.read()
            value = json.loads(raw) if raw and 'application/json' in response.getheader('Content-Type', '') else raw
            return response.status, value, response.headers
        finally:
            connection.close()

    def upload(self, status=201, *, user=None, workspace=None, data=None,
               filename='Scene reference.png', kind='auto'):
        result = self.raw_call('/api/studio/media', png_fixture() if data is None else data,
                               user=self.owner if user is None else user, workspace=workspace,
                               headers={'X-File-Name': quote(filename, safe=''), 'X-Media-Kind': kind})
        self.assertEqual(result[0], status, result[1])
        return result[1]

    def test_authenticated_entrypoints_preserve_classic_tools_and_scope_binding(self):
        login = self.h.expect(200, '/')
        self.assertNotIn(b'/workbench.js', login)
        for path in ('/studio', '/dashboard', '/api/studio/drafts', '/api/studio/media'):
            with self.subTest(anonymous=path):
                self.h.expect(401, path)
        main = self.request(200, '/')
        self.assertEqual(main, self.request(200, '/studio'))
        self.assertIn(b'/workspace-context.js', main)
        self.assertIn(b'/workbench.js', main)
        self.assertIn(b'/workbench.css', main)
        self.assertIn(b'/workbench-model.js', main)
        self.assertEqual(self.request(200, '/dashboard'), self.request(200, '/studio.html'))
        classic = self.request(200, '/creator')
        self.assertIn(b'/creator.js', classic)
        self.assertIn(b'/workspace-context.js', classic)
        for path in ('/workbench.js', '/workbench.css', '/workbench-model.js'):
            with self.subTest(asset=path):
                content = self.h.expect(200, path)
                self.assertIsInstance(content, bytes)
                self.assertGreater(len(content), 100)

    def test_capabilities_advertise_actual_workbench_and_four_minute_limit(self):
        caps = self.request(200, '/api/video/capabilities')
        self.assertEqual((caps['min_duration_seconds'], caps['max_duration_seconds']), (1, 240))
        self.assertEqual((caps['fps'], caps['max_scenes']), (30, 40))
        self.assertEqual(caps['studio'], {'drafts': True, 'media_upload': True,
                                         'generative_video': False, 'aspect_ratios': ['9:16'],
                                         'independent_audio_clips': False, 'source_audio': 'muted'})
        self.assertEqual(self.request(200, '/api/studio/drafts'), [])
        self.assertEqual(self.request(200, '/api/studio/media'), [])

    def test_draft_roundtrip_revision_conflict_and_no_render_side_effects(self):
        payload = draft_request()
        first = self.request(201, '/api/studio/drafts', payload)
        self.assertEqual(first['revision'], 1)
        self.assertEqual(first['document']['settings']['script'], payload['document']['settings']['script'])
        self.assertEqual(first['document']['scenes'][1]['narration'], '')
        self.assertEqual(self.request(200, '/api/studio/drafts/' + first['id']), first)
        update = dict(payload, id=first['id'], expected_revision=1, title='A newer edit')
        second = self.request(200, '/api/studio/drafts', update)
        self.assertEqual((second['id'], second['revision']), (first['id'], 2))
        self.assertEqual(second['document']['settings']['title'], 'A newer edit')
        self.request(409, '/api/studio/drafts', dict(update, title='Stale overwrite'))
        self.assertEqual(self.request(200, '/api/studio/drafts/' + first['id']), second)
        summaries = self.request(200, '/api/studio/drafts')
        self.assertEqual(len(summaries), 1)
        self.assertEqual((summaries[0]['id'], summaries[0]['scene_count']), (first['id'], 2))
        self.assertNotIn('document', summaries[0])
        self.assertNotIn('uid', summaries[0])
        self.assertEqual(self.request(200, '/api/projects'), [])
        billing = self.request(200, '/api/billing')
        self.assertEqual((billing['reserved'], billing['used']), (0, 0))

    def test_draft_authorization_viewer_stale_tab_and_crossworkspace(self):
        workspace = self.h.team(self.owner)
        viewer = self.h.register('workbench-viewer', verified=True)
        editor = self.h.register('workbench-editor', verified=True)
        outsider = self.h.register('workbench-outsider', verified=True)
        self.h.join(self.owner, workspace, viewer, 'viewer')
        self.h.join(self.owner, workspace, editor, 'editor')
        first = self.request(201, '/api/studio/drafts', draft_request(), user=editor, workspace=workspace)
        path = '/api/studio/drafts/' + first['id']
        self.assertEqual(self.request(200, path, user=viewer, workspace=workspace), first)
        self.request(403, '/api/studio/drafts', draft_request(), user=viewer, workspace=workspace)
        self.request(409, '/api/studio/drafts', draft_request(), workspace=self.owner['id'])
        self.request(409, '/api/studio/drafts', draft_request())
        self.request(409, '/api/studio/drafts', user=viewer, workspace=viewer['id'])
        self.request(404, path, user=outsider)
        self.assertEqual(self.request(200, '/api/studio/drafts', user=outsider), [])
        self.request(404, '/api/studio/drafts', dict(draft_request(), id=first['id'], expected_revision=1), user=outsider)
        self.request(200, '/api/workspaces/member', {'member': editor['id'], 'role': 'viewer'}, workspace=workspace)
        self.request(403, '/api/studio/drafts', dict(draft_request(), id=first['id'], expected_revision=1), user=editor, workspace=workspace)
        self.assertEqual(self.request(200, path, workspace=workspace), first)

    def test_draft_rejects_unknown_fields_invalid_bounds_and_persists_restart(self):
        first = self.request(201, '/api/studio/drafts', draft_request())
        for location in ('request', 'document', 'settings', 'scene'):
            payload = draft_request()
            target = payload if location == 'request' else payload['document'] if location == 'document' else payload['document']['settings'] if location == 'settings' else payload['document']['scenes'][0]
            target['api_key'] = 'never-persist-this-value'
            with self.subTest(location=location):
                self.request(400, '/api/studio/drafts', payload)
        for seconds in (0, 241, True, 30.5, '240'):
            payload = draft_request(); payload['document']['settings']['target_seconds'] = seconds
            with self.subTest(seconds=seconds):
                self.request(400, '/api/studio/drafts', payload)
        self.request(400, '/api/studio/drafts', dict(draft_request(), id=first['id']))
        self.h.restart()
        self.assertEqual(self.request(200, '/api/studio/drafts/' + first['id']), first)
        with self.h.db() as connection:
            stored = connection.execute('SELECT data_json FROM studio_drafts').fetchall()
        self.assertEqual(len(stored), 1)
        self.assertNotIn('never-persist-this-value', json.dumps(stored))

    def test_image_import_is_real_private_media_with_head_and_ranges(self):
        image = png_fixture()
        metadata = self.upload(data=image, filename='আমার ছবি.png')
        self.assertEqual(metadata['name'], 'আমার ছবি.png')
        self.assertEqual((metadata['kind'], metadata['width'], metadata['height']), ('image', 72, 128))
        self.assertEqual(metadata['sha256'], hashlib.sha256(image).hexdigest())
        self.assertEqual(metadata['bytes'], len(image))
        self.assertEqual(metadata['mime_type'], 'image/png')
        self.assertFalse(metadata['has_audio'])
        self.assertEqual(self.request(200, '/api/studio/media'), [metadata])
        path = '/media/' + metadata['id'] + '/content'
        status, content, headers = self.h.call(path, user=self.owner)
        self.assertEqual((status, content), (200, image))
        self.assertEqual(headers['Content-Type'], 'image/png')
        self.assertIn('private', headers['Cache-Control'])
        self.assertIn('no-store', headers['Cache-Control'])
        status, content, headers = self.h.call(path, user=self.owner, method='HEAD')
        self.assertEqual((status, content), (200, b''))
        self.assertEqual(int(headers['Content-Length']), len(image))
        status, content, headers = self.h.call(path, user=self.owner, headers={'Range': 'bytes=0-15'})
        self.assertEqual((status, content), (206, image[:16]))
        self.assertEqual(headers['Content-Range'], 'bytes 0-15/' + str(len(image)))

    def test_import_and_private_media_respect_workspace_and_viewer(self):
        workspace = self.h.team(self.owner)
        viewer = self.h.register('media-viewer', verified=True)
        outsider = self.h.register('media-outsider', verified=True)
        self.h.join(self.owner, workspace, viewer, 'viewer')
        metadata = self.upload(workspace=workspace)
        path = '/media/' + metadata['id'] + '/content'
        self.assertEqual(self.request(200, path, user=viewer, workspace=workspace), png_fixture())
        self.assertEqual(self.request(200, '/api/studio/media', user=viewer, workspace=workspace), [metadata])
        self.upload(status=403, user=viewer, workspace=workspace)
        self.upload(status=409, workspace=self.owner['id'])
        self.upload(status=409)
        self.h.expect(401, path)
        self.request(404, path, user=outsider)
        self.assertEqual(self.request(200, '/api/studio/media', user=outsider), [])
        self.request(409, path, user=outsider, workspace=workspace)
        self.request(200, '/api/workspaces/member', {'member': viewer['id'], 'role': 'remove'}, workspace=workspace)
        self.request(403, path, user=viewer, workspace=workspace)

    def test_import_rejects_untrusted_content_kind_and_oversized_request(self):
        self.upload(status=400, data=b'not an image or a video', filename='misleading.png')
        self.upload(status=400, data=b'<svg xmlns="http://www.w3.org/2000/svg"></svg>', filename='drawing.svg')
        self.upload(status=400, kind='video')
        self.upload(status=400, kind='audio')
        self.upload(status=400, filename='bad\x00name.png')
        status, _, _ = self.raw_call('/api/studio/media', b'', user=self.owner,
                                      headers={'Content-Length': str(100 * 1024 * 1024 + 1),
                                               'X-File-Name': 'large.mp4'})
        self.assertEqual(status, 413)
        self.assertEqual(self.request(200, '/api/studio/media'), [])

    def test_readonly_routes_and_query_strings_do_not_mutate_documents_or_assets(self):
        first = self.request(201, '/api/studio/drafts', draft_request())
        asset = self.upload()
        draft_path = '/api/studio/drafts/' + first['id']
        media_path = '/media/' + asset['id'] + '/content'
        self.request(405, draft_path, draft_request())
        self.request(405, media_path, {})
        for path in ('/api/studio/drafts', draft_path, '/api/studio/media'):
            with self.subTest(path=path):
                self.request(400, path + '?unexpected=1')
        self.assertEqual(self.request(200, draft_path), first)
        self.assertEqual(self.request(200, '/api/studio/media'), [asset])


if __name__ == '__main__':
    unittest.main()
