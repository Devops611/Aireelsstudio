"""Provider transport boundaries with in-memory HTTP responses; no networking."""
import http.client
import io
import json
from pathlib import Path
import ssl
import tempfile
import unittest
from unittest.mock import patch
import urllib.error
import urllib.request

import provider_common as p


class Reply:
    def __init__(self, body=b'{}', status=200, headers=None):
        self.stream=io.BytesIO(body); self.status=status;self.headers=headers or {}
    def read(self,size=-1):return self.stream.read(size)
    def __enter__(self):return self
    def __exit__(self,*args):self.stream.close()


class Opener:
    def __init__(self, replies):self.replies=list(replies);self.calls=[]
    def open(self, request, timeout=None):
        body=request.data
        if hasattr(body,'read'):
            chunks=[]
            while True:
                chunk=body.read(7)
                if not chunk:break
                chunks.append(chunk)
            body=b''.join(chunks)
        self.calls.append((request,body,timeout))
        if not self.replies:raise AssertionError('Unexpected HTTP request')
        reply=self.replies.pop(0)
        if isinstance(reply,BaseException):raise reply
        return reply


class ProviderTransportTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/'video.mp4';self.path.write_bytes(bytes(range(100)))

    def test_url_boundary(self):
        rejected=['http://api.linkedin.com/rest/posts','https://api.linkedin.com.attacker.invalid/rest/posts',
            'https://api.linkedin.com@attacker.invalid/rest/posts','https://user:secret@api.linkedin.com/rest/posts',
            'https://api.linkedin.com:444/rest/posts','https://127.0.0.1/rest/posts',
            'https://api.linkedin.com/rest/posts#fragment','https://api.linkedin.com/\\evil',
            'https://api.linkedin.com/rest/posts\nSecret: value','https://www.linkedin.com/feed/update/test']
        for url in rejected:
            with self.subTest(url=url),self.assertRaises(p.ProviderError):p.checked_url(url,'linkedin')
        self.assertEqual(p.checked_url('https://api.linkedin.com:443/rest/posts','linkedin'),'https://api.linkedin.com:443/rest/posts')
        with self.assertRaises(p.ProviderError):p.checked_url('https://oauth2.googleapis.com/token','youtube',upload=True)
        with self.assertRaises(p.ProviderError):p.Transport('unknown')

    def test_default_tls_validation_and_no_redirect_handler(self):
        with patch('provider_common.urllib.request.build_opener') as build:
            p.Transport('linkedin')
        handlers=build.call_args.args
        self.assertTrue(any(isinstance(handler,p.NoRedirect) for handler in handlers))
        tls=next(handler for handler in handlers if isinstance(handler,urllib.request.HTTPSHandler))._context
        self.assertTrue(tls.check_hostname);self.assertEqual(tls.verify_mode,ssl.CERT_REQUIRED)
        self.assertIsNone(p.NoRedirect().redirect_request(None,None,302,'redirect',{},'https://other.invalid'))

    def test_redirect_response_rejected_without_following_location(self):
        opener=Opener([Reply(b'',302,{'Location':'https://attacker.invalid/secret'})])
        t=p.Transport('linkedin',opener=opener)
        with self.assertRaises(p.ProviderTransportError) as raised:t.json('GET','https://api.linkedin.com/v2/userinfo',token='secret')
        self.assertEqual(raised.exception.status,302);self.assertFalse(raised.exception.uncertain)
        self.assertEqual(len(opener.calls),1);self.assertNotIn('attacker',str(raised.exception))

    def test_mutation_requires_fresh_marker_and_failed_lease_stops_network(self):
        opener=Opener([Reply(),Reply()]);writes=[]
        t=p.Transport('linkedin',on_write=lambda:writes.append('claimed'),opener=opener)
        with self.assertRaises(p.ProviderError):t.json('POST','https://api.linkedin.com/rest/posts',json_body={})
        self.assertEqual(opener.calls,[])
        t.mark_write();t.json('POST','https://api.linkedin.com/rest/posts',json_body={})
        with self.assertRaises(p.ProviderError):t.json('POST','https://api.linkedin.com/rest/posts',json_body={})
        self.assertEqual(writes,['claimed']);self.assertEqual(len(opener.calls),1)
        def denied():raise PermissionError('Lease expired')
        fenced=p.Transport('linkedin',on_write=denied,opener=opener)
        with self.assertRaises(PermissionError):fenced.mark_write()
        with self.assertRaises(p.ProviderError):fenced.json('POST','https://api.linkedin.com/rest/posts')
        self.assertEqual(len(opener.calls),1)

    def test_streams_only_requested_range_and_sets_actual_length(self):
        opener=Opener([Reply(b'',200,{'ETag':'part'})]);t=p.Transport('linkedin',opener=opener)
        t.mark_write();result=t.upload('PUT','https://www.linkedin.com/dms-uploads/part?signature=fake',self.path,
                                    token='token-secret',offset=25,length=34,headers={'Content-Length':'9999'})
        request,body,_=opener.calls[0]
        self.assertEqual(body,bytes(range(25,59)))
        self.assertEqual(request.get_header('Content-length'),'34')
        self.assertIsNone(request.get_header('Authorization'))
        self.assertEqual(result['headers']['etag'],'part')

    def test_all_authorization_header_spellings_removed_from_signed_upload(self):
        for headers in ({'authorization':'Bearer private'}, {'aUtHoRiZaTiOn':'Basic private'},
                        {'Authorization':'Bearer one','authorization':'Bearer two'}):
            with self.subTest(headers=headers):
                opener=Opener([Reply(b'')]);t=p.Transport('linkedin',opener=opener)
                t.mark_write();t.upload('PUT','https://www.linkedin.com/dms-uploads/part',self.path,headers=headers)
                self.assertFalse(any(k.lower()=='authorization' for k in dict(opener.calls[0][0].header_items())))

    def test_invalid_upload_ranges_and_symlinks_do_not_make_request(self):
        opener=Opener([]);t=p.Transport('linkedin',opener=opener)
        for kwargs in ({'offset':-1},{'offset':100},{'offset':True},{'length':0},{'length':101},{'length':True},{'offset':90,'length':11}):
            with self.assertRaises(p.ProviderError):t.upload('PUT','https://www.linkedin.com/dms-uploads/p',self.path,**kwargs)
        link=self.path.with_name('linked.mp4');link.symlink_to(self.path)
        with self.assertRaises(p.ProviderError):t.upload('PUT','https://www.linkedin.com/dms-uploads/p',link)
        self.assertEqual(opener.calls,[])

    def test_json_and_form_encoding_are_unambiguous(self):
        opener=Opener([Reply(),Reply()]);t=p.Transport('linkedin',opener=opener)
        t.mark_write();t.json('POST','https://api.linkedin.com/rest/posts',token='secret',json_body={'text':'বাংলা'})
        request,body,_=opener.calls[0]
        self.assertEqual(json.loads(body),{'text':'বাংলা'})
        self.assertEqual(int(request.get_header('Content-length')),len(body))
        self.assertEqual(request.get_header('Authorization'),'Bearer secret')
        t.mark_write();t.json('POST','https://www.linkedin.com/oauth/v2/accessToken',form={'code':'a+b&c'})
        self.assertEqual(opener.calls[1][1],b'code=a%2Bb%26c')
        with self.assertRaises(p.ProviderError):t.json('POST','https://api.linkedin.com/rest/posts',json_body={},form={})

    def test_headers_and_credentials_rejected_before_request(self):
        for headers in ({'X-Bad\nInjected':'x'},{'X-Test':'x\r\nSecret: value'},{'X-Test':123},{12:'value'}):
            opener=Opener([]);t=p.Transport('linkedin',opener=opener)
            with self.assertRaises(p.ProviderError):t.json('GET','https://api.linkedin.com/v2/userinfo',headers=headers)
            self.assertEqual(opener.calls,[])
        for token in ('token\r\nInjected: secret','token\x00secret',17):
            opener=Opener([]);t=p.Transport('linkedin',opener=opener)
            with self.assertRaises(p.ProviderError):t.json('GET','https://api.linkedin.com/v2/userinfo',token=token)
            self.assertEqual(opener.calls,[])

    def test_http_failure_hides_response_body_and_token_url(self):
        opener=Opener([urllib.error.HTTPError('https://api.linkedin.com/rest/posts?secret=url',403,'private reason',{},io.BytesIO(b'{"message":"access-token-secret"}'))])
        t=p.Transport('linkedin',opener=opener);t.mark_write()
        with self.assertRaises(p.ProviderTransportError) as raised:t.json('POST','https://api.linkedin.com/rest/posts',json_body={})
        self.assertEqual(raised.exception.status,403);self.assertTrue(raised.exception.uncertain)
        for secret in ('access-token-secret','private reason','secret=url'):
            self.assertNotIn(secret,str(raised.exception))

    def test_network_failures_are_sanitized_without_retry(self):
        for error in (urllib.error.URLError('token-secret'),TimeoutError('token-secret'),http.client.BadStatusLine('token-secret')):
            opener=Opener([error]);t=p.Transport('linkedin',opener=opener);t.mark_write()
            with self.assertRaises(p.ProviderTransportError) as raised:t.json('POST','https://api.linkedin.com/rest/posts',json_body={})
            self.assertTrue(raised.exception.uncertain);self.assertNotIn('token-secret',str(raised.exception));self.assertEqual(len(opener.calls),1)

    def test_response_shape_size_and_json_failures_are_bounded(self):
        for body in (b'provider token secret',b'"private scalar"',b'x'*(2*1024*1024+1)):
            opener=Opener([Reply(body)]);t=p.Transport('linkedin',opener=opener)
            with self.assertRaises(p.ProviderTransportError) as raised:t.json('GET','https://api.linkedin.com/v2/userinfo')
            self.assertFalse(raised.exception.uncertain);self.assertNotIn('private scalar',str(raised.exception))
        opener=Opener([Reply(b'',204),Reply(b'{}',308,{'Range':'bytes=0-99'})]);t=p.Transport('youtube',opener=opener)
        self.assertEqual(t.json('GET','https://www.googleapis.com/youtube/v3/channels')['data'],{})
        t.mark_write();self.assertEqual(t.json('PUT','https://www.googleapis.com/upload/youtube/session')['status'],308)

    def test_limited_reader_never_exposes_following_bytes(self):
        stream=io.BytesIO(b'abcdefghij');stream.seek(2);reader=p.LimitedReader(stream,4)
        self.assertEqual(reader.read(3),b'cde');self.assertEqual(reader.read(10),b'f');self.assertEqual(reader.read(),b'')
        self.assertEqual(stream.read(),b'ghij')


if __name__=='__main__':unittest.main()
