"""Controlled LinkedIn protocol fixtures. No external account or HTTP calls."""
import copy
import json
import os
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch

from provider_common import ProviderError
import providers_linkedin as li


AUTHOR = 'urn:li:person:verified_member'
VIDEO = 'urn:li:video:media_123'
POST = 'urn:li:ugcPost:1234567890'
TARGET = {'author': AUTHOR}
META = {'title': 'A useful idea', 'description': 'Plan (carefully) & create.', 'hashtags': '#Video #বাংলা', 'visibility': 'CONNECTIONS'}
MEDIA = {'size': 100000, 'duration': 8.0, 'format': 'mov,mp4,m4a,3gp,3g2,mj2', 'width': 1080, 'height': 1920}


def response(data=None, status=200, headers=None):
    return {'status': status, 'headers': headers or {}, 'data': {} if data is None else data}


def initialized(size=100000, ranges=None):
    return response({'value': {'video': VIDEO, 'uploadToken': 'opaque-upload-token',
        'uploadUrlsExpireAt': int(time.time()*1000)+60000,
        'uploadInstructions': ranges if ranges is not None else [
            {'firstByte': 0, 'lastByte': 49999, 'uploadUrl': 'https://www.linkedin.com/dms-uploads/media/part-one?signature=private'},
            {'firstByte': 50000, 'lastByte': size-1, 'uploadUrl': 'https://www.linkedin.com/dms-uploads/media/part-two?signature=private'}]}})


class FakeTransport:
    """Fences all writes; upload also reads the actual requested local range."""
    def __init__(self, replies):
        self.replies = list(replies)
        self.calls = []
        self.armed = False
        self.markers = 0

    def mark_write(self):
        if self.armed:
            raise AssertionError('A write was fenced twice without making its request')
        self.armed = True
        self.markers += 1

    def _request(self, method, url, details):
        if method != 'GET':
            if not self.armed:
                raise AssertionError('Missing durable write marker')
            self.armed = False
        elif self.armed:
            raise AssertionError('GET unexpectedly consumed a write marker')
        self.calls.append((method, url, details))
        if not self.replies:
            raise AssertionError('Unexpected provider call')
        result = self.replies.pop(0)
        if isinstance(result, BaseException):
            raise result
        return result

    def json(self, method, url, **details):
        return self._request(method, url, details)

    def upload(self, method, url, path, **details):
        with Path(path).open('rb') as file:
            file.seek(details.get('offset', 0))
            data = file.read(details.get('length'))
        return self._request(method, url, {**details, 'bytes': data})


class LinkedInProtocol(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name)/'video.mp4'
        self.path.write_bytes(b'a'*50000+b'b'*50000)
        self.env = patch.dict(os.environ, {'LINKEDIN_API_VERSION': '202611'})
        self.env.start(); self.addCleanup(self.env.stop)

    def checkpoint(self):
        return {'provider':'linkedin', 'phase':'video_processing', 'version':'202611',
                'author':AUTHOR, 'video':VIDEO, 'metadata':li.preflight(META,TARGET,MEDIA)}

    def test_exact_parts_finalize_then_status_before_post(self):
        transport = FakeTransport([initialized(), response(headers={'ETag':'"part-one"'}),
                                   response(headers={'etag':'part-two'}), response()])
        result = li.start(self.path, META, TARGET, 'access-secret', transport)
        self.assertEqual(result['state'], 'processing')
        self.assertEqual(transport.markers, 4)
        self.assertFalse(transport.replies)
        first = transport.calls[0]
        self.assertEqual(first[2]['json_body']['initializeUploadRequest'],
                         {'owner':AUTHOR,'fileSizeBytes':100000,'uploadCaptions':False,'uploadThumbnail':False})
        self.assertEqual(first[2]['headers']['LinkedIn-Version'], '202611')
        self.assertEqual(first[2]['headers']['X-Restli-Protocol-Version'], '2.0.0')
        self.assertEqual(transport.calls[1][2]['bytes'], b'a'*50000)
        self.assertEqual(transport.calls[2][2]['bytes'], b'b'*50000)
        self.assertIsNone(transport.calls[1][2]['token'])
        self.assertIsNone(transport.calls[2][2]['token'])
        final = transport.calls[3][2]['json_body']['finalizeUploadRequest']
        self.assertEqual(final, {'video':VIDEO,'uploadToken':'opaque-upload-token','uploadedPartIds':['part-one','part-two']})
        stored = json.dumps(result['checkpoint'])
        for secret in ('access-secret','opaque-upload-token','signature=private','uploadUrl'):
            self.assertNotIn(secret,stored)
        self.assertFalse(any(url == li.API+'/posts' for _,url,_ in transport.calls))

    def test_poll_waits_without_write(self):
        for provider_state in ('PROCESSING','WAITING_UPLOAD'):
            transport=FakeTransport([response({'status':provider_state,'owner':AUTHOR,'id':VIDEO})])
            result=li.poll(self.checkpoint(),TARGET,'secret',transport)
            self.assertEqual(result['state'],'processing')
            self.assertEqual(transport.markers,0)
            self.assertEqual(len(transport.calls),1)
            self.assertIn('urn%3Ali%3Avideo%3A',transport.calls[0][1])

    def test_available_video_creates_approved_post_once(self):
        transport=FakeTransport([response({'status':'AVAILABLE','owner':AUTHOR,'id':VIDEO}),
                                 response(status=201,headers={'X-RestLi-ID':POST})])
        result=li.poll(self.checkpoint(),TARGET,'access-secret',transport)
        self.assertEqual(result['state'],'published')
        self.assertEqual(result['remote_id'],POST)
        self.assertEqual(result['url'],'https://www.linkedin.com/feed/update/'+POST+'/')
        self.assertEqual(transport.markers,1)
        body=transport.calls[1][2]['json_body']
        self.assertEqual(body['author'],AUTHOR)
        self.assertEqual(body['visibility'],'CONNECTIONS')
        self.assertEqual(body['content']['media']['id'],VIDEO)
        self.assertEqual(body['lifecycleState'],'PUBLISHED')
        self.assertEqual(body['distribution']['feedDistribution'],'MAIN_FEED')
        self.assertIn('\\(carefully\\)',body['commentary'])
        self.assertIn('{hashtag|\\#|Video}',body['commentary'])
        no_more=FakeTransport([])
        again=li.poll(result['checkpoint'],TARGET,'access-secret',no_more)
        self.assertEqual(again['remote_id'],POST)
        self.assertEqual(no_more.calls,[])

    def test_provider_failed_and_unknown_states_do_not_create_post(self):
        for provider_state,result_state in [('PROCESSING_FAILED','failed'),('NEW_UNKNOWN_STATE','review')]:
            transport=FakeTransport([response({'status':provider_state,'processingFailureReason':'private provider detail'})])
            result=li.poll(self.checkpoint(),TARGET,'secret',transport)
            self.assertEqual(result['state'],result_state)
            self.assertEqual(transport.markers,0)
            self.assertNotIn('private provider detail',json.dumps(result))

    def test_wrong_or_unconfirmed_media_owner_cannot_publish(self):
        for fields in ({'owner':'urn:li:person:other','id':VIDEO},{'id':VIDEO},
                       {'owner':AUTHOR,'id':'urn:li:video:other'}):
            transport=FakeTransport([response({'status':'AVAILABLE',**fields})])
            with self.assertRaises(ProviderError):li.poll(self.checkpoint(),TARGET,'secret',transport)
            self.assertEqual(transport.markers,0)

    def test_changed_target_cannot_retarget_checkpoint(self):
        transport=FakeTransport([])
        with self.assertRaises(ProviderError):li.poll(self.checkpoint(),{'author':'urn:li:person:other'},'secret',transport)
        self.assertEqual(transport.calls,[])

    def test_post_identifier_required_and_not_taken_from_body(self):
        for headers in ({},{'x-restli-id':'https://attacker.invalid/token'},{'x-restli-id':'urn:li:video:123'}):
            transport=FakeTransport([response({'status':'AVAILABLE','owner':AUTHOR,'id':VIDEO}),
                response({'id':POST},status=201,headers=headers)])
            with self.assertRaises(ProviderError):li.poll(self.checkpoint(),TARGET,'secret',transport)
            self.assertEqual(transport.markers,1)
            self.assertEqual(len(transport.calls),2,'Uncertain create must never retry inside adapter')

    def test_network_failure_after_post_is_not_retried(self):
        error=RuntimeError('simulated disconnect after submission')
        transport=FakeTransport([response({'status':'AVAILABLE','owner':AUTHOR,'id':VIDEO}),error])
        with self.assertRaisesRegex(RuntimeError,'simulated disconnect'):
            li.poll(self.checkpoint(),TARGET,'secret',transport)
        self.assertEqual(transport.markers,1)
        self.assertEqual(len(transport.calls),2)

    def test_upload_destination_validation_prevents_token_or_media_leak(self):
        urls=['http://www.linkedin.com/dms-uploads/video','https://evil.linkedin.com/dms-uploads/video',
              'https://www.linkedin.com.attacker.invalid/dms-uploads/video','https://user:pass@www.linkedin.com/dms-uploads/video',
              'https://www.linkedin.com:8443/dms-uploads/video','https://www.linkedin.com/oauth/authorize',
              'https://127.0.0.1/dms-uploads/video','https://www.linkedin.com/dms-uploads/video#fragment']
        for url in urls:
            with self.subTest(url=url):
                initial=initialized();initial['data']['value']['uploadInstructions'][0]['uploadUrl']=url
                transport=FakeTransport([initial])
                with self.assertRaises(ProviderError):li.start(self.path,META,TARGET,'secret',transport)
                self.assertEqual(len(transport.calls),1)
                self.assertEqual(transport.markers,1)

    def test_all_ranges_validated_before_first_chunk(self):
        for ranges in ([{'firstByte':0,'lastByte':99998,'uploadUrl':'https://www.linkedin.com/dms-uploads/a'}],
                       [{'firstByte':1,'lastByte':99999,'uploadUrl':'https://www.linkedin.com/dms-uploads/a'}],
                       [{'firstByte':0,'lastByte':50000,'uploadUrl':'https://www.linkedin.com/dms-uploads/a'},
                        {'firstByte':50000,'lastByte':99999,'uploadUrl':'https://www.linkedin.com/dms-uploads/b'}],
                       [{'firstByte':False,'lastByte':99999,'uploadUrl':'https://www.linkedin.com/dms-uploads/a'}]):
            transport=FakeTransport([initialized(ranges=ranges)])
            with self.assertRaises(ProviderError):li.start(self.path,META,TARGET,'secret',transport)
            self.assertEqual(len(transport.calls),1)

    def test_expired_upload_url_and_missing_etag_stop_before_finalize(self):
        initial=initialized();initial['data']['value']['uploadUrlsExpireAt']=1
        transport=FakeTransport([initial])
        with self.assertRaises(ProviderError):li.start(self.path,META,TARGET,'secret',transport)
        self.assertEqual(len(transport.calls),1)
        transport=FakeTransport([initialized(),response(headers={})])
        with self.assertRaises(ProviderError):li.start(self.path,META,TARGET,'secret',transport)
        self.assertEqual(len(transport.calls),2)
        self.assertFalse(any('finalizeUpload' in url for _,url,_ in transport.calls))

    def test_explicit_visibility_and_verified_person_target_required(self):
        for meta,target in [(dict(META,visibility=''),TARGET),(dict(META,visibility='PRIVATE'),TARGET),
                            (dict(META,author=AUTHOR),TARGET),(META,{'author':'urn:li:organization:123'}),
                            (META,{'author':'urn:li:person:person?redirect=evil'}),(META,{})]:
            with self.assertRaises(ProviderError):li.preflight(meta,target,MEDIA)

    def test_version_and_media_validation(self):
        for version in ('','latest','202613','202600','2026-11'):
            with patch.dict(os.environ,{'LINKEDIN_API_VERSION':version}),self.assertRaises(ProviderError):
                li.preflight(META,TARGET,MEDIA)
        for extra in ({'size':True},{'size':74999},{'size':500000001},{'duration':float('nan')},
                      {'duration':float('inf')},{'duration':True},{'duration':2.99},{'duration':1801},
                      {'format':'webm'},{'format':None}):
            with self.assertRaises(ProviderError):li.preflight(META,TARGET,{**MEDIA,**extra})

    def test_plaintext_escaping_and_bounded_hashtags(self):
        result=li.preflight({**META,'description':'@[person](urn:li:person:someone) #literal *point*','hashtags':'#one, #one #বাংলা'},TARGET,MEDIA)
        self.assertIn('\\@\\[person\\]\\(',result['commentary'])
        self.assertIn('\\#literal',result['commentary'])
        self.assertEqual(result['hashtags'],'#one #বাংলা')
        with self.assertRaises(ProviderError):li.preflight({**META,'hashtags':'#tag)injection'},TARGET,MEDIA)
        with self.assertRaises(ProviderError):li.preflight({**META,'description':'x'*3000,'hashtags':'#extra'},TARGET,MEDIA)
        with self.assertRaises(ProviderError):li.preflight({**META,'title':'Secret\x00body'},TARGET,MEDIA)

    def test_invalid_file_never_initializes_remote_upload(self):
        for path in (self.path.with_name('missing.mp4'),self.path.with_name('other.webm')):
            transport=FakeTransport([])
            with self.assertRaises(ProviderError):li.start(path,META,TARGET,'secret',transport)
            self.assertEqual(transport.calls,[])
        link=self.path.with_name('link.mp4');link.symlink_to(self.path)
        with self.assertRaises(ProviderError):li.start(link,META,TARGET,'secret',FakeTransport([]))


if __name__=='__main__':
    unittest.main()
