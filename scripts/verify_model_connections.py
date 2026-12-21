#!/usr/bin/env python3
"""v2.4 local HTTP -> provider/bridge -> Director -> queue -> real MP4 acceptance.

The inference service returns a deterministic fixture storyboard. This verifies
protocol/application/media behavior, not the quality of a real model or GPU.
No external credentials, live publishing, GPU downloads or paid calls are used.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from test_v24_http import ModelHTTP
from verify_custom_duration import probe


def run(output):
    output.mkdir(parents=True, exist_ok=True)
    harness = ModelHTTP(methodName='runTest')
    harness.setUp()
    worker = None
    log = None
    report = {'release': '2.4.0', 'result': 'running', 'scope': 'controlled local inference plus actual media',
              'real_gpu_inference': False, 'live_provider_api': False, 'live_publication': False,
              'inference_fixture': 'deterministic JSON storyboard from loopback HTTP', 'renders': []}
    started = time.monotonic()
    try:
        harness.h.restart(LOCAL_RENDER_WORKERS='1', RENDER_POLL_SECONDS='.1', RENDER_TIMEOUT_SECONDS='1800')
        storyboard = {'scenes': [
            {'narration': 'Connection ready. Turn one clear idea into a video.', 'visual': 'orbit', 'transition': 'fade'},
            {'narration': 'Choose your own model and keep the complete narration.', 'visual': 'grid', 'transition': 'slide'},
        ]}
        harness.fixture.storyboard = lambda: json.dumps(storyboard)
        cases = [('direct', 'openai', 'exact'), ('bridge', 'ollama', 'natural')]
        for transport, adapter, pacing in cases:
            if transport == 'direct':
                connection = harness.save(adapter)
                harness.select(connection)
            else:
                connection = harness.save(adapter, transport='bridge', api_key='', base_url='')
                issued = harness.action(connection, 'bridge_token', expires_hours=1)
                connection = issued['connection']
                harness.select(connection)
                log = (harness.h.state/'acceptance-worker.log').open('wb')
                environment = {'PATH': os.environ.get('PATH', '/usr/bin:/bin'), 'PYTHONUNBUFFERED': '1',
                               'STUDIO_GPU_TOKEN': issued['worker_token'], 'LOCAL_MODEL_API_KEY': 'acceptance-runtime-key'}
                worker = subprocess.Popen([sys.executable, 'scripts/gpu_bridge.py', '--studio-url', harness.h.origin,
                    '--local-base-url', harness.fixture.origin, '--adapter', 'ollama', '--model', 'fixture-model',
                    '--device', 'local protocol fixture; no GPU', '--session-seconds', '120',
                    '--allow-http-localhost'], cwd=ROOT, env=environment, stdin=subprocess.DEVNULL, stdout=log, stderr=log)
                deadline = time.monotonic()+8
                while True:
                    current = next(x for x in harness.request(200, '/api/models/connections')['connections'] if x['id']==connection['id'])
                    if current['bridge']['online']:
                        break
                    if time.monotonic()>deadline or worker.poll() is not None:
                        raise AssertionError('Protocol worker did not become available')
                    time.sleep(.05)
            print(f'Generating through {transport}/{adapter}; deterministic fixture, no GPU.', flush=True)
            plan = harness.request(200, '/api/plan', harness.plan_input(pacing_mode=pacing))
            assert plan['scenes'] == [dict(scene, duration=0) for scene in storyboard['scenes']], plan
            assert plan['model_source']['transport'] == transport
            spec = {'title': f'v2.4 {transport} model connection', 'script': '\n'.join(s['narration'] for s in plan['scenes']),
                    'storyboard': plan['scenes'], 'target_seconds': 17, 'pacing_mode': pacing,
                    'model_source': plan['model_source'], 'voice_provider': 'offline', 'language': 'en',
                    'style': 'neon' if transport == 'bridge' else 'cinematic', 'music': True, 'sfx': True}
            queued = harness.request(201, '/api/projects', spec)
            deadline = time.monotonic()+240
            progress_at = 0
            while True:
                job = next(j for j in harness.request(200, '/api/projects') if j['id']==queued['id'])
                if job['status'] in ('ready', 'failed', 'cancelled'):
                    break
                if time.monotonic()>deadline:
                    raise AssertionError('Media acceptance timed out')
                if time.monotonic()-progress_at>=15:
                    print(f'{transport}: render {job["status"]} {job.get("progress", 0)}%', flush=True)
                    progress_at=time.monotonic()
                time.sleep(.2)
            assert job['status']=='ready', {k: job.get(k) for k in ('status', 'error')}
            prefix = f'AI-Reels-Studio-v2.4-{transport.title()}-Demo'
            for name, suffix in (('video.mp4', '.mp4'), ('captions.srt', '.srt'),
                                 ('scene-manifest.json', '-manifest.json'), ('project.json', '-project.json')):
                raw = harness.request(200, '/projects/'+job['id']+'/'+name)
                (output/(prefix+suffix)).write_bytes(raw if isinstance(raw, bytes) else json.dumps(raw, indent=2, ensure_ascii=False).encode())
            media = probe(output/(prefix+'.mp4'))
            assert (media['width'],media['height'],media['fps'])==(1080,1920,'30/1'), media
            assert (media['video_codec'],media['audio_codec'])==('h264','aac'), media
            assert media['max_keyframe_gap_seconds']<=2.000001, media
            assert media['video_frames']<=17*30 and media['video_frames']>0, media
            assert job['model_source']==plan['model_source'], job
            assert job['scenes']==[s['narration'] for s in storyboard['scenes']], job
            if pacing=='exact':
                assert media['video_frames']==510, media
            else:
                assert media['video_frames']<510, media
            report['renders'].append({'transport':transport,'adapter':adapter,'pacing_mode':pacing,
                'target_seconds':17,'actual_seconds':media['container_duration'],'probe':media,
                'complete_narration_preserved':True,'model_source_preserved':True,
                'files':{p.name:{'bytes':p.stat().st_size,'sha256':hashlib.sha256(p.read_bytes()).hexdigest()}
                         for p in output.glob(prefix+'*')}})
            print(f'{transport}: verified {media["video_frames"]} frames at 1080x1920.', flush=True)
            if transport=='bridge':
                harness.action(connection, 'revoke_bridge')
                worker.wait(8)
                assert worker.returncode==2
                log.flush()
                text=(harness.h.state/'acceptance-worker.log').read_text()
                assert issued['worker_token'] not in text and 'acceptance-runtime-key' not in text
        billing=harness.request(200,'/api/billing')
        assert billing['reserved']==0 and billing['used']==4, billing
        report.update(result='passed',duration_seconds=round(time.monotonic()-started,3),
                      provider_requests=len(harness.fixture.requests),billing={'used':billing['used'],'reserved':billing['reserved']},
                      bridge_revocation_verified=True,max_video_seconds=harness.request(200,'/api/video/capabilities')['max_duration_seconds'])
        (output/'model-connection-acceptance.json').write_text(json.dumps(report,indent=2)+'\n')
        return report
    finally:
        if worker is not None and worker.poll() is None:
            worker.terminate(); worker.wait(8)
        if log is not None:
            log.close()
        harness.doCleanups()


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True)
    args=parser.parse_args()
    result=run(args.output.resolve())
    print(json.dumps({key:result[key] for key in ('release','result','duration_seconds','real_gpu_inference','provider_requests','billing')}))
