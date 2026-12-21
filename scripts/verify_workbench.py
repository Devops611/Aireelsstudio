"""Real local Studio draft -> imported media -> narration -> queue -> export.

This is a technical composition demo, not a Runway/Kling generation sample.
Uses only local procedural test media and an optional user-supplied reference
image. External providers and live publication are disabled by the HTTP harness.
"""
import argparse
import hashlib
import http.client
import json
from pathlib import Path
import shutil
import subprocess
import sys
import time
from urllib.parse import quote

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from test_v20_http import V20HTTP
from test_workbench_http import png_fixture
from studio_drafts import canonical_document
from visual_composer import render_scene_base
from visual_sync import validate_report
from verify_custom_duration import probe


def run(output, reference=None, hold_seconds=0):
    output.mkdir(parents=True, exist_ok=True)
    sources = output / 'sources'
    sources.mkdir(exist_ok=True)
    still = sources / 'Workspace-reference.png'
    still.write_bytes(reference.read_bytes() if reference else png_fixture(360, 640))
    silent = sources / 'Workflow-silent.mp4'
    clip = sources / 'Workflow-source.mp4'
    render_scene_base(silent, 'workflow', 90, '10212F', '65DFC9', transition='slide')
    subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-y', '-i', str(silent),
        '-f', 'lavfi', '-i', 'sine=frequency=900:sample_rate=48000:duration=3',
        '-map', '0:v:0', '-map', '1:a:0', '-c:v', 'copy', '-c:a', 'aac', '-shortest', str(clip)], check=True)
    silent.unlink()
    harness = V20HTTP(methodName='runTest')
    harness.setUp()
    started = time.monotonic()
    report = {'release':'2.7.0','result':'running','external_provider_calls':False,
              'live_generation_tested':False,'live_publication':False,
              'demo_scope':'Technical imported image/video composition with real offline narration; not generative cinema.'}
    try:
        harness.restart(LOCAL_RENDER_WORKERS='1', RENDER_POLL_SECONDS='.1', RENDER_TIMEOUT_SECONDS='600')
        user = harness.register('workbench-acceptance', verified=True)
        def request(status,path,payload=None,**options):
            return harness.expect(status,path,payload,user=user,**options)
        def upload(file):
            connection = http.client.HTTPConnection('127.0.0.1',harness.port,timeout=45)
            try:
                connection.request('POST','/api/studio/media',file.read_bytes(),{
                    'Cookie':user['cookie'],'Origin':harness.origin,
                    'X-File-Name':quote(file.name,safe=''),'X-Media-Kind':'auto',
                    'Content-Type':'application/octet-stream'})
                response=connection.getresponse();result=json.loads(response.read())
                assert response.status==201,result
                return result
            finally:
                connection.close()
        imported = [upload(still),upload(clip)]
        assert imported[1]['has_audio'] is True
        lines = ['Use the reference to arrange your studio workspace.',
                 'Keep the visual and complete narration together in every scene.',
                 'Review the finished video with captions and sound before export.']
        settings = {'title':'Studio workbench · imported media proof','script':'\n'.join(lines),
                    'target_seconds':30,'pacing_mode':'natural','style':'cinematic',
                    'language':'en','voice_provider':'offline','voice_gender':'female',
                    'alignment':'native','caption_mode':'plain','music':True,'sfx':True,
                    'voice_volume':1,'music_volume':.5,'speed':0}
        board = [{'narration':lines[0],'headline':'Your studio. Your workflow.',
                  'media_asset_id':imported[0]['id'],'media_fit':'contain'},
                 {'narration':lines[1],'headline':'One scene. One complete voice.',
                  'media_asset_id':imported[1]['id'],'media_fit':'cover','media_start':.1},
                 {'narration':lines[2],'headline':'Review. Then export.','visual_kind':'publishing'}]
        document = canonical_document({'settings':settings,'scenes':board})
        first = request(201,'/api/studio/drafts',{'document':document})
        saved = request(200,'/api/studio/drafts',{'id':first['id'],'expected_revision':1,'document':document})
        assert saved['revision']==2
        assert request(200,'/api/studio/drafts/'+saved['id'])['document']==document
        request(409,'/api/studio/drafts',{'id':saved['id'],'expected_revision':1,'document':document})
        prepared = request(200,'/api/script/prepare',dict(document['settings'],storyboard=document['scenes']))
        assert [row['narration'] for row in prepared['scenes']]==lines
        assert [row['media_asset_id'] for row in prepared['scenes'][:2]]==[row['id'] for row in imported]
        spec = dict(document['settings'],storyboard=prepared['scenes'])
        pricing = request(200,'/api/projects/quote',spec)
        assert pricing['credits']==3
        headers={'Idempotency-Key':'v27-imported-media-acceptance'}
        job=request(201,'/api/projects',spec,headers=headers)
        assert request(201,'/api/projects',spec,headers=headers)['id']==job['id']
        print('Rendering imported image + video + built-in scene through the real worker.',flush=True)
        deadline=time.monotonic()+600
        while time.monotonic()<deadline:
            job=next(item for item in request(200,'/api/projects') if item['id']==job['id'])
            if job['status']=='ready':break
            if job['status']=='failed':raise AssertionError(job['error'])
            time.sleep(.2)
        else:raise TimeoutError('Workbench render did not complete')
        validate_report(job['visual_sync'],job)
        assert job['scenes']==lines
        assert [row['kind'] for row in job['visual_sync']['scenes']]==['imported_media','imported_media','publishing']
        assert all(row['media_source']['source_audio']=='muted' for row in job['visual_sync']['scenes'][:2])
        prefix='AI-Reels-Studio-v2.7-Imported-Media-Demo'
        for source,suffix in [('video.mp4','.mp4'),('captions.srt','.srt'),
                              ('scene-manifest.json','-manifest.json'),('project.json','-project.json')]:
            data=request(200,'/projects/'+job['id']+'/'+source)
            (output/(prefix+suffix)).write_bytes(data if isinstance(data,bytes)
                else json.dumps(data,indent=2,ensure_ascii=False).encode())
        video=output/(prefix+'.mp4');inspection=probe(video)
        assert (inspection['width'],inspection['height'],inspection['fps'])==(1080,1920,'30/1')
        assert (inspection['video_codec'],inspection['audio_codec'])==('h264','aac')
        assert (inspection['audio_sample_rate'],inspection['audio_channels'])==(48000,2)
        assert inspection['max_keyframe_gap_seconds']<=2.000001
        assert inspection['video_frames']==job['actual_frames']<=900
        srt=(output/(prefix+'.srt')).read_text()
        text=' '.join(' '.join(block.splitlines()[2:]) for block in srt.strip().split('\n\n'))
        assert text.split()==' '.join(lines).split()
        decoded=subprocess.check_output(['ffmpeg','-nostdin','-v','error','-i',str(video),
            '-vn','-ar','48000','-ac','2','-f','s16le','-'],stderr=subprocess.PIPE)
        samples=np.frombuffer(decoded,dtype='<i2').astype(float)/32768
        rms=float(np.sqrt(np.mean(samples*samples)));assert rms>.001
        billing=request(200,'/api/billing')
        assert billing['reserved']==0 and billing['used']==3
        for name,value in [('studio-draft.json',saved),('media-library.json',imported),('video-capabilities.json',request(200,'/api/video/capabilities'))]:
            (output/name).write_text(json.dumps(value,indent=2,ensure_ascii=False))
        report.update(result='passed',elapsed_seconds=round(time.monotonic()-started,3),
            media_probe=inspection,draft_revisions=[1,2],stale_save_rejected=True,
            complete_narration_retained=True,caption_words_preserved=True,
            imports=[{key:item[key] for key in ('id','kind','sha256','has_audio','width','height','duration')} for item in imported],
            render_idempotency=True,credit_captured_once=3,remaining_reserved_credits=0,
            audio_rms_dbfs=round(20*np.log10(rms),3),decoded_audio_sha256=hashlib.sha256(decoded).hexdigest(),
            visual_receipts=job['visual_sync']['scenes'],scene_timing=job['scene_timing'])
        (output/'workbench-acceptance.json').write_text(json.dumps(report,indent=2,ensure_ascii=False))
        print(json.dumps({'result':'passed','seconds':inspection['video_duration'],'frames':inspection['video_frames'],'audio_rms_dbfs':report['audio_rms_dbfs']}),flush=True)
        if hold_seconds:
            print('Temporary browser review URL: '+harness.origin,flush=True)
            end=time.monotonic()+hold_seconds
            while time.monotonic()<end:time.sleep(.5)
    finally:
        harness.tearDown();harness.doCleanups()
    return report


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--reference-image',type=Path)
    parser.add_argument('--hold-seconds',type=int,default=0)
    arguments=parser.parse_args()
    run(arguments.output.resolve(),arguments.reference_image,arguments.hold_seconds)
