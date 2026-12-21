"""Meta adapter contract tests. All provider replies are controlled local fixtures."""
from __future__ import annotations

import io
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest import mock

from provider_common import ProviderError, ProviderTransportError, Transport
import providers_meta as meta


TOKEN = 'fixture-token-not-real'
PAGE = {'id': '12001', 'kind': 'page'}
INSTAGRAM = {'id': '17840001', 'kind': 'instagram', 'page_id': '12001', 'login': 'facebook'}
METADATA = {'title': 'A studio reel', 'description': 'A clear idea.', 'hashtags': '#studio', 'visibility': 'public'}
MEDIA = {'format': 'mp4', 'duration': 8, 'width': 1080, 'height': 1920, 'fps': 30,
         'size': 1000, 'video_codec': 'h264', 'audio_codec': 'aac', 'pixel_format': 'yuv420p',
         'field_order': 'progressive', 'audio_sample_rate': 48000, 'audio_channels': 2,
         'audio_profile': 'LC', 'audio_bit_rate': 192000}
FB_OPEN = {'video_id': '99001', 'upload_url': 'https://rupload.facebook.com/video-upload/v27.0/99001'}
IG_OPEN = {'id': '88001', 'uri': 'https://rupload.facebook.com/ig-api-upload/v27.0/88001'}
FB_CHECKPOINT = {'provider': 'facebook', 'version': 'v27.0', 'target_id': PAGE['id'],
                 'remote_id': '99001', 'phase': 'publishing'}
IG_CHECKPOINT = {'provider': 'instagram', 'version': 'v27.0', 'target_id': INSTAGRAM['id'],
                 'page_id': PAGE['id'], 'remote_id': '88001', 'phase': 'container'}


def response(data, status=200):
    return {'status': status, 'headers': {}, 'data': data}


class FakeHTTPResponse(io.BytesIO):
    def __init__(self, data):
        super().__init__(json.dumps(data).encode())
        self.status = 200
        self.headers = {'Content-Type': 'application/json'}


class RecordingOpener:
    """Exercises the real transport's request encoding without an HTTP server."""
    def __init__(self, *replies):
        self.replies = list(replies)
        self.calls = []
        self.events = []

    def mark_write(self):
        self.events.append('mark')

    def open(self, request, timeout):
        self.events.append(request.get_method())
        body = request.data
        if hasattr(body, 'read'):
            body = body.read()
        self.calls.append({'url': request.full_url, 'method': request.get_method(),
                           'headers': {key.lower(): value for key, value in request.header_items()},
                           'body': body})
        if not self.replies:
            raise AssertionError('Unexpected HTTP request')
        return FakeHTTPResponse(self.replies.pop(0))


class FixtureTransport:
    """Recording transport which fails unless each write is freshly fenced."""
    def __init__(self, *replies, fail_mark=False):
        self.replies = list(replies)
        self.calls = []
        self.events = []
        self.marked = False
        self.fail_mark = fail_mark

    def mark_write(self):
        self.events.append('mark')
        if self.fail_mark:
            raise ProviderError('Publishing lease expired')
        self.marked = True

    def _request(self, kind, method, url, **kwargs):
        if method not in ('GET', 'HEAD') and not self.marked:
            raise AssertionError('A remote write was not freshly fenced')
        self.marked = False
        self.events.append(method)
        self.calls.append({'kind': kind, 'method': method, 'url': url, **kwargs})
        if not self.replies:
            raise AssertionError('An unexpected provider request was attempted')
        reply = self.replies.pop(0)
        if isinstance(reply, Exception):
            raise reply
        return reply

    def json(self, method, url, **kwargs):
        return self._request('json', method, url, **kwargs)

    def upload(self, method, url, path, **kwargs):
        return self._request('upload', method, url, path=str(path), **kwargs)


class MetaPublishingTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.path = Path(temporary.name) / 'fixture.mp4'
        # Container/codec inspection belongs to the worker. These are opaque
        # local bytes; adapters must forward them without parsing or networking.
        self.path.write_bytes(b'local controlled upload fixture')
        version = mock.patch.dict(os.environ, {'META_API_VERSION': 'v27.0'})
        version.start()
        self.addCleanup(version.stop)
        network = mock.patch('socket.create_connection', side_effect=AssertionError('Real network access is forbidden in fixture tests'))
        network.start()
        self.addCleanup(network.stop)

    def test_preflight_returns_only_validated_platform_metadata(self):
        result = meta.preflight('instagram', {**METADATA, 'untrusted': 'discard'}, INSTAGRAM, MEDIA)
        self.assertEqual(result['caption'], 'A studio reel\n\nA clear idea.\n\n#studio')
        self.assertTrue(result['is_ai_generated'])
        self.assertFalse(result['share_to_feed'])
        self.assertNotIn('untrusted', result)
        self.assertEqual(meta.preflight('facebook', METADATA, PAGE, MEDIA)['formatted_description'], 'A clear idea.\n\n#studio')

    def test_meta_requires_an_explicit_public_choice(self):
        for provider, target in [('facebook', PAGE), ('instagram', INSTAGRAM)]:
            for visibility in (None, '', 'private', 'unlisted'):
                with self.subTest(provider=provider, visibility=visibility), self.assertRaises(ProviderError):
                    meta.preflight(provider, {**METADATA, 'visibility': visibility}, target, MEDIA)

    def test_destination_and_login_constraints_precede_network_effects(self):
        cases = [('facebook', {**PAGE, 'kind': 'profile'}),
                 ('facebook', {**PAGE, 'id': '12001/other'}),
                 ('instagram', {**INSTAGRAM, 'login': 'instagram'}),
                 ('instagram', {**INSTAGRAM, 'page_id': ''})]
        for provider, target in cases:
            transport = FixtureTransport()
            with self.subTest(provider=provider, target=target), self.assertRaises(ProviderError):
                meta.start(provider, self.path, METADATA, target, TOKEN, transport)
            self.assertEqual(transport.calls, [])

    def test_media_limits_are_validated_before_publishing(self):
        for patch in ({'duration': 2.99}, {'duration': 90.01}, {'size': 300_000_001},
                      {'width': 1920, 'height': 1080}, {'width': 360, 'height': 640},
                      {'fps': 23}, {'fps': 61}, {'duration': float('nan')},
                      {'format': 'webm'}, {'video_codec': 'vp9'}, {'audio_codec': 'opus'},
                      {'video_codec': None}, {'size': True}, {'audio_sample_rate': 44100},
                      {'audio_channels': 1}, {'audio_profile': 'HE-AAC'}, {'audio_bit_rate': 70000},
                      {'audio_codec': 'none'}, {'pixel_format': 'yuv444p'}, {'field_order': 'tt'}):
            with self.subTest(patch=patch), self.assertRaises(ProviderError):
                meta.preflight('facebook', METADATA, PAGE, {**MEDIA, **patch})
        self.assertEqual(meta.preflight('instagram', METADATA, INSTAGRAM, {**MEDIA, 'duration': 900})['visibility'], 'public')
        with self.assertRaises(ProviderError):
            meta.preflight('instagram', METADATA, INSTAGRAM, {**MEDIA, 'duration': 901})

    def test_caption_and_boolean_limits_are_not_silently_truncated(self):
        cases = [{'description': 'x' * 2200},
                 {'hashtags': ' '.join('#tag' + str(i) for i in range(31))},
                 {'description': ' '.join('@person' + str(i) for i in range(21))},
                 {'is_ai_generated': 'false'}, {'share_to_feed': 1}]
        for patch in cases:
            with self.subTest(patch=patch), self.assertRaises(ProviderError):
                meta.preflight('instagram', {**METADATA, **patch}, INSTAGRAM, MEDIA)
        with self.assertRaises(ProviderError):
            meta.preflight('facebook', {**METADATA, 'description': 'x' * 5000}, PAGE, MEDIA)

    def test_explicit_api_version_must_be_well_formed(self):
        for version in ('', '27.0', 'v27.0/other', 'v27.0?token=secret'):
            with self.subTest(version=version), mock.patch.dict(os.environ, {'META_API_VERSION': version}), self.assertRaises(ProviderError):
                meta.preflight('facebook', METADATA, PAGE, MEDIA)

    def test_facebook_upload_finish_and_publication_are_distinct(self):
        transport = FixtureTransport(response(FB_OPEN), response({'success': True}), response({'success': True}))
        result = meta.start('facebook', self.path, METADATA, PAGE, TOKEN, transport)
        self.assertEqual(result['state'], 'processing')
        self.assertEqual(result['url'], '')
        self.assertEqual(result['checkpoint'], FB_CHECKPOINT)
        self.assertEqual(transport.events, ['mark', 'POST', 'mark', 'POST', 'mark', 'POST'])
        self.assertEqual(transport.calls[0]['url'], 'https://graph.facebook.com/v27.0/12001/video_reels')
        self.assertEqual(transport.calls[0]['json_body'], {'upload_phase': 'start'})
        upload = transport.calls[1]
        self.assertEqual(upload['url'], FB_OPEN['upload_url'])
        self.assertEqual(upload['headers']['Authorization'], 'OAuth ' + TOKEN)
        self.assertIsNone(upload['token'])
        self.assertEqual(upload['headers']['file_size'], str(self.path.stat().st_size))
        self.assertEqual((upload['offset'], upload['length']), (0, self.path.stat().st_size))
        finish = transport.calls[2]['json_body']
        self.assertEqual(finish['upload_phase'], 'finish')
        self.assertEqual(finish['video_state'], 'PUBLISHED')
        self.assertEqual(finish['video_id'], '99001')
        self.assertTrue(finish['is_ai_generated'])
        self.assertNotIn(TOKEN, json.dumps(result))
        self.assertNotIn('rupload', json.dumps(result))

    def test_facebook_accepts_the_documented_unversioned_upload_path(self):
        opened = {**FB_OPEN, 'upload_url': 'https://rupload.facebook.com/video-upload/99001'}
        transport = FixtureTransport(response(opened), response({'success': True}), response({'success': True}))
        self.assertEqual(meta.start('facebook', self.path, METADATA, PAGE, TOKEN, transport)['state'], 'processing')

    def test_facebook_with_real_transport_encodes_json_and_streams_bytes(self):
        opener = RecordingOpener(FB_OPEN, {'success': True}, {'success': True},
            {'status': {'video_status': 'ready', 'publishing_phase': {'publish_status': 'published'}}})
        transport = Transport('facebook', on_write=opener.mark_write, opener=opener)
        pending = meta.start('facebook', self.path, METADATA, PAGE, TOKEN, transport)
        published = meta.poll('facebook', pending['checkpoint'], PAGE, TOKEN, transport)
        self.assertEqual(published['state'], 'published')
        self.assertEqual(opener.events, ['mark', 'POST', 'mark', 'POST', 'mark', 'POST', 'GET'])
        self.assertEqual(opener.calls[0]['headers']['authorization'], 'Bearer ' + TOKEN)
        self.assertEqual(json.loads(opener.calls[0]['body']), {'upload_phase': 'start'})
        upload = opener.calls[1]
        self.assertEqual(upload['headers']['authorization'], 'OAuth ' + TOKEN)
        self.assertEqual(upload['headers']['file_size'], str(self.path.stat().st_size))
        self.assertEqual(upload['headers']['content-length'], str(self.path.stat().st_size))
        self.assertEqual(upload['body'], self.path.read_bytes())
        self.assertEqual(json.loads(opener.calls[2]['body'])['video_state'], 'PUBLISHED')

    def test_upload_destinations_are_bound_to_meta_host_and_remote_id(self):
        urls = ['http://rupload.facebook.com/video-upload/99001',
                'https://rupload.facebook.com.attacker.invalid/video-upload/99001',
                'https://127.0.0.1/video-upload/99001',
                'https://user:password@rupload.facebook.com/video-upload/99001',
                'https://rupload.facebook.com:444/video-upload/99001',
                'https://rupload.facebook.com/video-upload/99002',
                'https://rupload.facebook.com/video-upload/v99.0/99001',
                'https://rupload.facebook.com/video-upload/99001#fragment',
                'https://rupload.facebook.com/video-upload/99001\n']
        for url in urls:
            transport = FixtureTransport(response({**FB_OPEN, 'upload_url': url}))
            with self.subTest(url=url), self.assertRaises(ProviderError):
                meta.start('facebook', self.path, METADATA, PAGE, TOKEN, transport)
            self.assertEqual(len(transport.calls), 1)

    def test_rejected_or_unacknowledged_upload_is_not_finished(self):
        for reply in (response({'success': False}), response({'success': 'true'}),
                      response({'error': {'message': 'PRIVATE_PROVIDER_DETAIL ' + TOKEN}}),
                      response({'message': 'PRIVATE_PROVIDER_DETAIL'}, status=403)):
            transport = FixtureTransport(response(FB_OPEN), reply)
            with self.subTest(reply=reply), self.assertRaises(ProviderError) as caught:
                meta.start('facebook', self.path, METADATA, PAGE, TOKEN, transport)
            self.assertNotIn(TOKEN, str(caught.exception))
            self.assertNotIn('PRIVATE_PROVIDER_DETAIL', str(caught.exception))
            self.assertEqual(len(transport.calls), 2)

    def test_uncertain_write_failure_propagates_without_retry(self):
        failure = ProviderTransportError('Provider connection failed.', uncertain=True)
        transport = FixtureTransport(response(FB_OPEN), failure)
        with self.assertRaises(ProviderTransportError) as caught:
            meta.start('facebook', self.path, METADATA, PAGE, TOKEN, transport)
        self.assertIs(caught.exception, failure)
        self.assertTrue(caught.exception.uncertain)
        self.assertEqual(len(transport.calls), 2)

    def test_a_failed_lease_fence_prevents_the_request(self):
        transport = FixtureTransport(fail_mark=True)
        with self.assertRaisesRegex(ProviderError, 'lease expired'):
            meta.start('facebook', self.path, METADATA, PAGE, TOKEN, transport)
        self.assertEqual(transport.calls, [])

    def test_facebook_ready_without_publication_stays_processing(self):
        transport = FixtureTransport(response({'status': {'video_status': 'ready', 'processing_phase': {'status': 'completed'}}}))
        result = meta.poll('facebook', FB_CHECKPOINT, PAGE, TOKEN, transport)
        self.assertEqual(result['state'], 'processing')
        self.assertEqual(result['url'], '')
        self.assertEqual(transport.events, ['GET'])

    def test_facebook_confirmed_publication_returns_canonical_url(self):
        for publishing in ({'publish_status': 'published'}, {'status': 'completed'}):
            transport = FixtureTransport(response({'status': {'video_status': 'ready', 'publishing_phase': publishing}}))
            with self.subTest(publishing=publishing):
                result = meta.poll('facebook', FB_CHECKPOINT, PAGE, TOKEN, transport)
            self.assertEqual(result['state'], 'published')
            self.assertEqual(result['url'], 'https://www.facebook.com/reel/99001/')
            self.assertEqual(result['checkpoint']['url_source'], 'canonical_video_id')

    def test_facebook_explicit_nonpublic_status_never_becomes_published(self):
        for publish_status in ('draft', 'scheduled'):
            transport = FixtureTransport(response({'status': {'video_status': 'ready',
                'publishing_phase': {'status': 'completed', 'publish_status': publish_status}}}))
            with self.subTest(status=publish_status):
                self.assertEqual(meta.poll('facebook', FB_CHECKPOINT, PAGE, TOKEN, transport)['state'], 'review')

    def test_facebook_failure_details_are_sanitized(self):
        for status in ({'video_status': 'upload_failed'},
                       {'publishing_phase': {'publish_status': 'error'}},
                       {'processing_phase': {'status': 'not_started', 'error': {'message': TOKEN}}}):
            transport = FixtureTransport(response({'status': status}))
            result = meta.poll('facebook', FB_CHECKPOINT, PAGE, TOKEN, transport)
            self.assertEqual(result['state'], 'failed')
            self.assertNotIn(TOKEN, json.dumps(result))

    def test_instagram_container_upload_uses_local_bytes(self):
        transport = FixtureTransport(response(IG_OPEN), response({'success': True}))
        result = meta.start('instagram', self.path, METADATA, INSTAGRAM, TOKEN, transport)
        self.assertEqual(result['state'], 'processing')
        self.assertEqual(result['checkpoint'], IG_CHECKPOINT)
        self.assertEqual(transport.events, ['mark', 'POST', 'mark', 'POST'])
        self.assertEqual(transport.calls[0]['url'], 'https://graph.facebook.com/v27.0/17840001/media')
        body = transport.calls[0]['json_body']
        self.assertEqual(body['media_type'], 'REELS')
        self.assertEqual(body['upload_type'], 'resumable')
        self.assertNotIn('video_url', body)
        self.assertEqual(transport.calls[1]['url'], IG_OPEN['uri'])
        self.assertNotIn(TOKEN, json.dumps(result))

    def test_instagram_with_real_transport_preserves_publish_checkpoint(self):
        opener = RecordingOpener(IG_OPEN, {'success': True}, {'status_code': 'FINISHED'}, {'id': '77001'},
            {'id': '77001', 'media_product_type': 'REELS', 'permalink': 'https://www.instagram.com/reel/AbC12_x/'})
        transport = Transport('instagram', on_write=opener.mark_write, opener=opener)
        uploaded = meta.start('instagram', self.path, METADATA, INSTAGRAM, TOKEN, transport)
        acknowledged = meta.poll('instagram', uploaded['checkpoint'], INSTAGRAM, TOKEN, transport)
        self.assertEqual(acknowledged['checkpoint']['media_id'], '77001')
        self.assertEqual(len(opener.calls), 4)
        published = meta.poll('instagram', acknowledged['checkpoint'], INSTAGRAM, TOKEN, transport)
        self.assertEqual(published['state'], 'published')
        self.assertEqual(opener.events, ['mark', 'POST', 'mark', 'POST', 'GET', 'mark', 'POST', 'GET'])
        self.assertEqual(opener.calls[1]['body'], self.path.read_bytes())
        self.assertEqual(opener.calls[1]['headers']['authorization'], 'OAuth ' + TOKEN)
        self.assertEqual(opener.calls[1]['headers']['file_size'], str(self.path.stat().st_size))
        self.assertEqual(json.loads(opener.calls[3]['body']), {'creation_id': '88001'})

    def test_instagram_publish_ack_is_saved_before_permalink_read(self):
        transport = FixtureTransport(response({'status_code': 'FINISHED'}), response({'id': '77001'}))
        ack = meta.poll('instagram', IG_CHECKPOINT, INSTAGRAM, TOKEN, transport)
        self.assertEqual(ack['state'], 'processing')
        self.assertEqual(ack['remote_id'], '77001')
        self.assertEqual(ack['checkpoint']['phase'], 'media')
        self.assertEqual(transport.events, ['GET', 'mark', 'POST'])
        self.assertEqual(transport.calls[1]['url'], 'https://graph.facebook.com/v27.0/17840001/media_publish')
        self.assertEqual(transport.calls[1]['json_body'], {'creation_id': '88001'})
        later = FixtureTransport(response({'id': '77001', 'permalink': 'https://www.instagram.com/reel/AbC12_x/?igsh=tracking', 'media_product_type': 'REELS'}))
        result = meta.poll('instagram', ack['checkpoint'], INSTAGRAM, TOKEN, later)
        self.assertEqual(result['state'], 'published')
        self.assertEqual(result['url'], 'https://www.instagram.com/reel/AbC12_x/')
        self.assertEqual(result['checkpoint']['url_source'], 'provider_permalink')
        self.assertEqual(later.events, ['GET'])

    def test_instagram_processing_does_not_publish_early(self):
        transport = FixtureTransport(response({'status_code': 'IN_PROGRESS'}))
        result = meta.poll('instagram', IG_CHECKPOINT, INSTAGRAM, TOKEN, transport)
        self.assertEqual(result['state'], 'processing')
        self.assertEqual(transport.events, ['GET'])

    def test_instagram_container_recovery_never_repeats_an_acknowledged_publish(self):
        transport = FixtureTransport(response({'status_code': 'PUBLISHED'}))
        result = meta.poll('instagram', IG_CHECKPOINT, INSTAGRAM, TOKEN, transport)
        self.assertEqual(result['state'], 'review')
        self.assertEqual(transport.events, ['GET'])
        self.assertEqual(result['url'], '')

    def test_instagram_failed_and_expired_container_are_terminal(self):
        for status in ('ERROR', 'EXPIRED'):
            transport = FixtureTransport(response({'status_code': status, 'status': 'SECRET_PROVIDER_TEXT'}))
            result = meta.poll('instagram', IG_CHECKPOINT, INSTAGRAM, TOKEN, transport)
            self.assertEqual(result['state'], 'failed')
            self.assertNotIn('SECRET_PROVIDER_TEXT', json.dumps(result))

    def test_instagram_unknown_container_status_is_rejected(self):
        transport = FixtureTransport(response({'status_code': 'SECRET_UNKNOWN_STATUS'}))
        with self.assertRaises(ProviderError) as caught:
            meta.poll('instagram', IG_CHECKPOINT, INSTAGRAM, TOKEN, transport)
        self.assertNotIn('SECRET_UNKNOWN_STATUS', str(caught.exception))
        self.assertEqual(transport.events, ['GET'])

    def test_instagram_permalink_read_failure_never_republishes(self):
        checkpoint = {**IG_CHECKPOINT, 'phase': 'media', 'media_id': '77001'}
        transport = FixtureTransport(ProviderTransportError('Provider connection failed.', uncertain=False))
        with self.assertRaises(ProviderTransportError):
            meta.poll('instagram', checkpoint, INSTAGRAM, TOKEN, transport)
        self.assertEqual(transport.events, ['GET'])
        self.assertEqual(checkpoint['media_id'], '77001')

    def test_instagram_permalink_cannot_target_an_untrusted_site(self):
        checkpoint = {**IG_CHECKPOINT, 'phase': 'media', 'media_id': '77001'}
        for link in ('https://attacker.invalid/reel/abc/', 'https://www.instagram.com@attacker.invalid/reel/abc/',
                     'javascript:alert(1)', 'https://www.instagram.com/accounts/login/',
                     {'unexpected': 'response'}, 'https://www.instagram.com/reel/abc/\n'):
            transport = FixtureTransport(response({'id': '77001', 'permalink': link}))
            with self.subTest(link=link), self.assertRaises(ProviderError):
                meta.poll('instagram', checkpoint, INSTAGRAM, TOKEN, transport)
            self.assertEqual(transport.events, ['GET'])

    def test_instagram_pending_link_and_mismatched_product_are_not_success(self):
        checkpoint = {**IG_CHECKPOINT, 'phase': 'media', 'media_id': '77001'}
        pending = meta.poll('instagram', checkpoint, INSTAGRAM, TOKEN, FixtureTransport(response({'id': '77001'})))
        self.assertEqual(pending['state'], 'processing')
        mismatch = meta.poll('instagram', checkpoint, INSTAGRAM, TOKEN,
            FixtureTransport(response({'id': '77001', 'media_product_type': 'FEED', 'permalink': 'https://www.instagram.com/p/abc/'})))
        self.assertEqual(mismatch['state'], 'review')
        with self.assertRaises(ProviderError):
            meta.poll('instagram', checkpoint, INSTAGRAM, TOKEN, FixtureTransport(response({'id': '77002'})))

    def test_checkpoint_binding_rejects_destination_and_version_changes(self):
        cases = [('facebook', {**FB_CHECKPOINT, 'target_id': '12002'}, PAGE),
                 ('facebook', {**FB_CHECKPOINT, 'version': None}, PAGE),
                 ('facebook', {**FB_CHECKPOINT, 'provider': 'instagram'}, PAGE),
                 ('instagram', {**IG_CHECKPOINT, 'page_id': '12002'}, INSTAGRAM),
                 ('instagram', {**IG_CHECKPOINT, 'phase': 'media'}, INSTAGRAM)]
        for provider, checkpoint, target in cases:
            transport = FixtureTransport()
            with self.subTest(checkpoint=checkpoint), self.assertRaises(ProviderError):
                meta.poll(provider, checkpoint, target, TOKEN, transport)
            self.assertEqual(transport.calls, [])

    def test_checkpoint_version_is_pinned_and_unrecognized_fields_are_removed(self):
        checkpoint = {**FB_CHECKPOINT, 'raw_token': TOKEN, 'raw_response': {'secret': TOKEN}}
        transport = FixtureTransport(response({'status': {'video_status': 'processing'}}))
        with mock.patch.dict(os.environ, {'META_API_VERSION': 'v99.0'}):
            result = meta.poll('facebook', checkpoint, PAGE, TOKEN, transport)
        self.assertIn('/v27.0/', transport.calls[0]['url'])
        self.assertNotIn(TOKEN, json.dumps(result))

    def test_invalid_credentials_and_missing_media_never_start_uploads(self):
        for token in ('', 'abc\r\nInjected: header', None):
            transport = FixtureTransport()
            with self.subTest(token=token), self.assertRaises(ProviderError):
                meta.start('facebook', self.path, METADATA, PAGE, token, transport)
            self.assertEqual(transport.calls, [])
        transport = FixtureTransport()
        with self.assertRaises(ProviderError):
            meta.start('facebook', self.path.with_name('missing.mp4'), METADATA, PAGE, TOKEN, transport)
        self.assertEqual(transport.calls, [])


if __name__ == '__main__':
    unittest.main()
