"""YouTube adapter protocol tests. Controlled HTTP responses; no live uploads."""
import json
from pathlib import Path
import socket
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit,parse_qs
from provider_common import ProviderError,ProviderTransportError,Transport
import providers_youtube as yt
from test_provider_transport import Opener,Reply

CHANNEL='UC'+'A'*22
VIDEO='A1b2C3d4E5f'
TARGET={'id':CHANNEL,'kind':'channel'}
META={'title':'Studio reel','description':'A clear idea.','hashtags':'#Studio','visibility':'unlisted',
      'made_for_kids':False,'contains_synthetic_media':True}
MEDIA={'size':100000,'duration':8,'width':1080,'height':1920,'fps':30,'format':'mp4','video_codec':'h264','audio_codec':'aac'}
SESSION='https://www.googleapis.com/upload/youtube/v3/videos?upload_id=fixture-session'

def reply(value,status=200,headers=None):return Reply(json.dumps(value).encode(),status,headers)
def owned():return reply({'items':[{'id':CHANNEL}]})
def video(status='processed',visibility='unlisted',processing='succeeded',channel=CHANNEL):
    return {'items':[{'id':VIDEO,'snippet':{'channelId':channel},'status':{'uploadStatus':status,'privacyStatus':visibility},'processingDetails':{'processingStatus':processing}}]}
CP={'provider':'youtube','remote_id':VIDEO,'channel_id':CHANNEL,'visibility':'unlisted'}

class YouTubeAdapterTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory();self.addCleanup(self.tmp.cleanup)
        self.path=Path(self.tmp.name)/'fixture.mp4';self.path.write_bytes(b'media-fixture'*10000)
        self.network=patch.object(socket,'create_connection',side_effect=AssertionError('Live networking is forbidden'))
        self.network.start();self.addCleanup(self.network.stop)
        self.meta=yt.preflight(META,TARGET,MEDIA)

    def transport(self,replies):
        opener=Opener(replies);markers=[]
        return Transport('youtube',opener=opener,on_write=lambda:markers.append(True)),opener,markers

    def test_requires_explicit_audience_and_boolean_disclosures(self):
        for missing in ('visibility','made_for_kids','contains_synthetic_media'):
            value=dict(META);value.pop(missing)
            with self.subTest(missing=missing),self.assertRaises(ProviderError):yt.preflight(value,TARGET,MEDIA)
        for field in ('made_for_kids','contains_synthetic_media'):
            with self.assertRaises(ProviderError):yt.preflight({**META,field:'false'},TARGET,MEDIA)
        self.assertEqual(self.meta['description'],'A clear idea.\n#Studio')
        self.assertEqual(yt.preflight(self.meta,TARGET,MEDIA),self.meta)

    def test_rejects_invalid_metadata_media_and_channel(self):
        for title in ('',' '*3,'x'*101,'Bad <title>'):
            with self.assertRaises(ProviderError):yt.preflight({**META,'title':title},TARGET,MEDIA)
        with self.assertRaises(ProviderError):yt.preflight({**META,'description':'অ'*1700},TARGET,MEDIA)
        with self.assertRaises(ProviderError):yt.preflight(META,{'id':'other'},MEDIA)
        for change in ({'size':500000001},{'size':0},{'duration':float('nan')},{'duration':901}):
            with self.assertRaises(ProviderError):yt.preflight(META,TARGET,{**MEDIA,**change})

    def test_resumable_protocol_streams_exact_bytes_and_disclosures(self):
        t,o,marks=self.transport([owned(),Reply(b'',200,{'Location':SESSION}),reply({'id':VIDEO,'snippet':{'channelId':CHANNEL}},201)])
        result=yt.start(self.path,self.meta,TARGET,'fixture-token',t)
        self.assertEqual(result['state'],'processing');self.assertEqual(len(marks),2)
        self.assertEqual(result['checkpoint'],CP);self.assertNotIn('fixture-token',json.dumps(result));self.assertNotIn('fixture-session',json.dumps(result))
        request,body,_=o.calls[1];data=json.loads(body)
        self.assertEqual(data['status'],{'privacyStatus':'unlisted','selfDeclaredMadeForKids':False,'containsSyntheticMedia':True})
        self.assertEqual(data['snippet']['title'],'Studio reel')
        self.assertEqual(request.get_header('X-upload-content-length'),str(self.path.stat().st_size))
        self.assertEqual(parse_qs(urlsplit(request.full_url).query)['uploadType'],['resumable'])
        self.assertEqual(o.calls[2][1],self.path.read_bytes());self.assertEqual(o.calls[2][0].get_method(),'PUT')

    def test_current_channel_must_match_before_any_write(self):
        for items in ([],[{'id':'UC'+'B'*22}],[{'id':CHANNEL},{'id':'UC'+'B'*22}]):
            t,o,marks=self.transport([reply({'items':items})])
            with self.assertRaises(ProviderError):yt.start(self.path,self.meta,TARGET,'token',t)
            self.assertEqual(marks,[]);self.assertEqual(len(o.calls),1)

    def test_missing_or_untrusted_session_never_receives_bytes(self):
        for session in ('http://www.googleapis.com/upload','https://attacker.invalid/upload','https://www.googleapis.com@attacker.invalid/upload',None):
            t,o,marks=self.transport([owned(),Reply(b'',200,{} if session is None else {'Location':session})])
            with self.assertRaises(ProviderError):yt.start(self.path,self.meta,TARGET,'secret',t)
            self.assertEqual(len(o.calls),2);self.assertEqual(len(marks),1)

    def test_incomplete_ack_is_not_published_or_repeated(self):
        for status,body in ((308,{}),(200,{}),(201,{'id':'invalid'})):
            t,o,marks=self.transport([owned(),Reply(b'',200,{'Location':SESSION}),reply(body,status)])
            with self.assertRaises(ProviderError):yt.start(self.path,self.meta,TARGET,'secret',t)
            self.assertEqual(len(o.calls),3);self.assertEqual(len(marks),2)

    def test_upload_channel_mismatch_requires_review(self):
        t,o,_=self.transport([owned(),Reply(b'',200,{'Location':SESSION}),reply({'id':VIDEO,'snippet':{'channelId':'UC'+'B'*22}},201)])
        with self.assertRaises(ProviderError):yt.start(self.path,self.meta,TARGET,'secret',t)
        self.assertEqual(len(o.calls),3)

    def test_processed_video_reports_actual_privacy(self):
        for visibility in ('public','unlisted','private'):
            t,o,marks=self.transport([reply(video(visibility=visibility))])
            result=yt.poll(CP,TARGET,'secret',t)
            self.assertEqual(result['state'],'published');self.assertEqual(result['visibility'],visibility)
            self.assertEqual(result['url'],'https://www.youtube.com/watch?v='+VIDEO);self.assertEqual(marks,[])
            if visibility!='unlisted':self.assertIn('Requested audience differs',result['detail'])

    def test_processing_is_polled_without_a_write(self):
        t,o,marks=self.transport([reply(video('uploaded','unlisted','processing'))])
        self.assertEqual(yt.poll(CP,TARGET,'secret',t)['state'],'processing')
        self.assertEqual(marks,[]);self.assertEqual(len(o.calls),1)

    def test_failed_processing_is_terminal(self):
        for state in ('failed','rejected','deleted'):
            t,_,_=self.transport([reply(video(state))]);self.assertEqual(yt.poll(CP,TARGET,'secret',t)['state'],'failed')

    def test_missing_video_requires_review(self):
        t,_,_=self.transport([reply({'items':[]})]);self.assertEqual(yt.poll(CP,TARGET,'secret',t)['state'],'review')

    def test_invalid_checkpoint_or_response_owner_cannot_complete(self):
        t,o,_=self.transport([])
        with self.assertRaises(ProviderError):yt.poll({**CP,'channel_id':'other'},TARGET,'secret',t)
        self.assertEqual(o.calls,[])
        t,o,_=self.transport([reply(video(channel='UC'+'B'*22))])
        with self.assertRaises(ProviderError):yt.poll(CP,TARGET,'secret',t)

    def test_unknown_audience_cannot_claim_success(self):
        t,_,_=self.transport([reply(video(visibility='unknown'))])
        with self.assertRaises(ProviderError):yt.poll(CP,TARGET,'secret',t)

    def test_read_transport_failure_is_preserved_for_queue_backoff(self):
        t,o,_=self.transport([TimeoutError('do not leak sensitive response')])
        with self.assertRaises(ProviderTransportError) as error:yt.poll(CP,TARGET,'secret',t)
        self.assertFalse(error.exception.uncertain)
        self.assertNotIn('sensitive',str(error.exception))

if __name__=='__main__':unittest.main()
