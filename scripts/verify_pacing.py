"""Real v2.3 exact/natural HTTP → queue → narration → 1080p acceptance.

Renders the same short and long scripts in both pacing modes, verifies measured
reports against actual media, and proves failed fit releases credits. Local
English speech and sandbox billing only. Run with a fresh state directory:
python scripts/verify_pacing.py --output ./pacing-check --state ./pacing-state
"""
import argparse
import http.client
import json
import math
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time

from verify_custom_duration import LONG_SCRIPT, SHORT_SCRIPT, probe

ROOT = Path(__file__).resolve().parents[1]
LONG_SCRIPT = LONG_SCRIPT.replace(
    'The final video uses the chosen duration while preserving the complete spoken story.',
    'The final video follows your selected timing mode while preserving the complete spoken story.')


def check_report(result, media, mode, target):
    frames = result['actual_frames']
    seconds = frames / 30
    assert result['pacing_mode'] == mode and result['target_seconds'] == target, result
    assert result['timing_mode'] == ('target' if mode == 'exact' else 'natural'), result
    assert (media['width'], media['height'], media['fps']) == (1080, 1920, '30/1'), media
    assert (media['video_codec'], media['audio_codec']) == ('h264', 'aac'), media
    assert media['audio_sample_rate'] == 48000 and media['audio_channels'] == 2, media
    assert media['video_frames'] == media['video_packets'] == frames, media
    assert 30 <= frames <= target * 30 <= 7200, media
    if mode == 'exact':
        assert frames == target * 30, media
    for key in ('video_duration', 'container_duration', 'audio_duration'):
        assert abs(media[key] - seconds) <= .0000011, media
    assert media['max_keyframe_gap_seconds'] <= 2.000001, media
    assert abs(result['duration'] - seconds) <= .000001, result
    assert abs(sum(result['actual_durations']) - seconds) <= .000001, result
    assert abs(result['narration_seconds'] + result['added_hold_seconds'] - seconds) <= .000002, result
    assert abs(result['unused_target_seconds'] - (target - seconds)) <= .000001, result
    scene_timing = result['scene_timing']
    assert len(scene_timing) == len(result['scenes']), result
    assert sum(scene['frames'] for scene in scene_timing) == frames, result
    for index, scene in enumerate(scene_timing):
        assert scene['scene'] == index + 1, scene
        assert abs(scene['duration'] - scene['frames'] / 30) <= .000001, scene
        assert abs(scene['narration_seconds'] + scene['added_hold_seconds'] - scene['duration']) <= .000002, scene
        assert scene['narration_seconds'] > 0 and scene['added_hold_seconds'] >= 0, scene
    assert abs(sum(s['narration_seconds'] for s in scene_timing) - result['narration_seconds']) <= .00001
    assert abs(sum(s['added_hold_seconds'] for s in scene_timing) - result['added_hold_seconds']) <= .00001
    if mode == 'natural':
        required = sum(math.ceil((round(s['narration_seconds'] * 48000) + 26400) / 1600)
                       for s in scene_timing)
        assert frames == max(30, required), (frames, required)


def run(state, output):
    state.mkdir(parents=True, exist_ok=True)
    output.mkdir(parents=True, exist_ok=True)
    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0))
        port = listener.getsockname()[1]
    origin = 'http://127.0.0.1:' + str(port)
    environment = {
        'PATH': os.getenv('PATH', '/usr/bin:/bin'), 'PYTHONUNBUFFERED': '1',
        'STUDIO_STATE': str(state), 'PUBLIC_ORIGIN': origin, 'BIND': '127.0.0.1', 'PORT': str(port),
        'DATABASE_URL': '', 'STUDIO_ENV': 'development', 'SECURE_COOKIE': '0',
        'REQUIRE_EMAIL_VERIFICATION': '0', 'MAIL_MODE': 'file', 'MAIL_WORKER': '0',
        'BILLING_MODE': 'sandbox', 'STORAGE_DRIVER': 'local', 'LOCAL_RENDER_WORKERS': '2',
        'PUBLISH_WORKER': '0', 'ENABLE_LIVE_PUBLISH': '0', 'RENDER_POLL_SECONDS': '.2',
        'RENDER_TIMEOUT_SECONDS': '1800',
    }
    cookie = ''

    def call(path, body=None, expected=200, headers=None):
        connection = http.client.HTTPConnection('127.0.0.1', port, timeout=30)
        try:
            connection.request('GET' if body is None else 'POST', path,
                               body=None if body is None else json.dumps(body).encode(), headers={
                                   'Content-Type': 'application/json', 'Origin': origin,
                                   'Cookie': cookie, **(headers or {})})
            response = connection.getresponse()
            raw = response.read()
            result = json.loads(raw) if 'application/json' in response.getheader('Content-Type', '') else raw
            if response.status != expected:
                raise AssertionError((path, response.status, result))
            return result, response.headers
        finally:
            connection.close()

    def wait_job(pid):
        started = time.monotonic()
        last_log = -15
        while time.monotonic() - started < 1800:
            job = next(item for item in call('/api/projects')[0] if item['id'] == pid)
            elapsed = time.monotonic() - started
            if elapsed - last_log >= 15:
                print(json.dumps({'event': 'render_progress', 'target': job.get('target_seconds'),
                                  'pacing_mode': job.get('pacing_mode'), 'status': job['status'],
                                  'progress': job.get('progress'), 'elapsed_seconds': round(elapsed, 1)}), flush=True)
                last_log = elapsed
            if job['status'] in ('ready', 'failed', 'cancelled'):
                return job
            time.sleep(.5)
        raise RuntimeError('Acceptance render exceeded 1800 seconds')

    started = time.monotonic()
    with (state / 'gateway.log').open('wb') as log:
        process = subprocess.Popen([sys.executable, str(ROOT / 'gateway.py')], cwd=ROOT,
                                   env=environment, stdin=subprocess.DEVNULL, stdout=log, stderr=log)
        try:
            for _ in range(150):
                if process.poll() is not None:
                    raise RuntimeError('Gateway did not start: ' + (state / 'gateway.log').read_text()[-2000:])
                try:
                    call('/readyz')
                    break
                except OSError:
                    time.sleep(.1)
            else:
                raise RuntimeError('Gateway readiness timed out')
            assert call('/healthz')[0]['version'] == '2.3.0'
            _, headers = call('/auth/register', {
                'email': 'pacing-acceptance@example.test', 'password': 'local-pacing-test-123456'})
            cookie = headers['Set-Cookie'].split(';', 1)[0]
            owner = call('/auth/me')[0]['id']
            limits = call('/api/video/capabilities')[0]
            assert limits['max_duration_seconds'] == 240
            assert limits['pacing_modes'] == ['exact', 'natural']
            call('/api/billing/sandbox', {'plan': 'pro'})
            before = call('/api/billing')[0]
            outputs, failures, comparisons = [], [], []
            total_cost = 0
            for seconds, script in ((17, SHORT_SCRIPT), (240, LONG_SCRIPT)):
                pair = []
                for mode in ('exact', 'natural'):
                    prepared = call('/api/script/prepare', {
                        'script': script, 'target_seconds': seconds, 'pacing_mode': mode})[0]
                    narration = '\n'.join(scene['narration'] for scene in prepared['scenes'])
                    assert narration.split() == script.split()
                    assert prepared['fit_report']['basis'] == 'heuristic'
                    board = prepared['scenes']
                    for index, scene in enumerate(board):
                        scene['visual'] = ('orbit', 'grid', 'pulse')[index % 3]
                        scene['transition'] = ('fade', 'slide', 'zoom')[index % 3]
                    payload = {
                        'title': f'{seconds}s {mode} narration comparison', 'style': 'cinematic',
                        'script': narration, 'storyboard': board, 'target_seconds': seconds,
                        'pacing_mode': mode, 'language': 'en', 'voice_provider': 'offline',
                        'caption_mode': 'karaoke', 'music': True, 'sfx': True, 'music_volume': .65,
                    }
                    quote = call('/api/projects/quote', payload)[0]
                    key = {'Idempotency-Key': f'pacing-{seconds}-{mode}'}
                    job = call('/api/projects', payload, expected=201, headers=key)[0]
                    replay = call('/api/projects', payload, expected=201, headers=key)[0]
                    assert job['id'] == replay['id']
                    total_cost += quote['credits']
                    result = wait_job(job['id'])
                    assert result['status'] == 'ready', result
                    folder = state / owner / 'projects' / job['id']
                    video = folder / 'video.mp4'
                    media = probe(video)
                    check_report(result, media, mode, seconds)
                    manifest = json.loads((folder / 'scene-manifest.json').read_text())
                    assert manifest['target_seconds'] == seconds
                    assert manifest['pacing_mode'] == mode
                    assert manifest['actual_frames'] == result['actual_frames']
                    assert manifest['scenes'][-1]['end_frame'] == result['actual_frames']
                    assert [scene['text'] for scene in manifest['scenes']] == result['scenes']
                    srt = (folder / 'captions.srt').read_text()
                    caption_text = ' '.join(line for line in srt.splitlines()
                                            if line and not line.isdigit() and '-->' not in line)
                    assert caption_text.split() == script.split(), 'The captions lost narration words'
                    received, range_headers = call('/projects/' + job['id'] + '/video.mp4', expected=206,
                                                   headers={'Range': 'bytes=0-31'})
                    assert len(received) == 32 and range_headers['Content-Range'].startswith('bytes 0-31/')
                    name = f'AI-Reels-Studio-v2.3-{seconds}s-{mode.title()}-Demo'
                    for asset, suffix in (('video.mp4', '.mp4'), ('captions.srt', '.srt'),
                                          ('scene-manifest.json', '-manifest.json')):
                        shutil.copyfile(folder / asset, output / (name + suffix))
                    (output / (name + '-script.txt')).write_text(script, encoding='utf-8')
                    evidence = {
                        'requested_seconds': seconds, 'pacing_mode': mode,
                        'scene_count': quote['scenes'], 'credit_cost': quote['credits'],
                        'complete_script_and_captions': True, 'idempotent_submission': True,
                        'preparation_fit_report': prepared['fit_report'],
                        'timing': {field: result[field] for field in (
                            'duration', 'actual_frames', 'fps', 'narration_seconds', 'timing_mode',
                            'container_duration', 'pacing_mode', 'added_hold_seconds',
                            'unused_target_seconds', 'scene_timing')}, 'media': media,
                    }
                    outputs.append(evidence)
                    pair.append(evidence)
                    print(json.dumps({'event': 'render_verified', 'target_seconds': seconds,
                                      'pacing_mode': mode, 'actual_seconds': result['duration'],
                                      'narration_seconds': result['narration_seconds'],
                                      'added_hold_seconds': result['added_hold_seconds']}), flush=True)
                exact, natural = pair
                assert abs(exact['timing']['narration_seconds'] - natural['timing']['narration_seconds']) < .000001
                assert natural['timing']['duration'] < exact['timing']['duration']
                comparisons.append({
                    'target_seconds': seconds, 'same_narration_seconds': exact['timing']['narration_seconds'],
                    'exact_duration': exact['timing']['duration'],
                    'natural_duration': natural['timing']['duration'],
                    'exact_added_hold_seconds': exact['timing']['added_hold_seconds'],
                    'natural_added_hold_seconds': natural['timing']['added_hold_seconds'],
                    'removed_target_padding_seconds': round(exact['timing']['added_hold_seconds']
                                                             - natural['timing']['added_hold_seconds'], 6),
                })

            for mode in ('exact', 'natural'):
                invalid = {
                    'script': 'This complete sentence has far too many spoken words to fit into only one second.',
                    'target_seconds': 1, 'pacing_mode': mode, 'voice_provider': 'offline',
                }
                job = call('/api/projects', invalid, expected=201)[0]
                failed = wait_job(job['id'])
                assert failed['status'] == 'failed', failed
                assert not (state / owner / 'projects' / job['id'] / 'video.mp4').exists()
                assert 'second' in failed.get('error', '').lower(), failed
                failures.append({'pacing_mode': mode, 'status': 'failed', 'message': failed['error'],
                                 'output_video_created': False, 'credits_captured': 0})
            after = call('/api/billing')[0]
            assert after['reserved'] == 0
            assert after['used'] - before['used'] == total_cost
            assert before['available'] - after['available'] == total_cost
            receipt = {
                'release': '2.3.0', 'result': 'passed', 'database': 'sqlite',
                'pipeline': 'real HTTP → durable queue → offline English speech → FFmpeg → authenticated download',
                'provider_credentials_inherited': False, 'live_charges': 0, 'real_social_posts': 0,
                'maximum_supported_video_seconds': 240, 'outputs': outputs,
                'comparisons': comparisons, 'unfit_narration': failures,
                'credits': {'captured': total_cost, 'reserved_after_completion': 0},
                'elapsed_seconds': round(time.monotonic() - started, 2),
            }
            (output / 'pacing-validation.json').write_text(json.dumps(receipt, indent=2), encoding='utf-8')
            print(json.dumps({'result': 'passed', 'comparisons': comparisons,
                              'credits': receipt['credits'], 'elapsed_seconds': receipt['elapsed_seconds']}, indent=2), flush=True)
            return receipt
        finally:
            process.terminate()
            try:
                process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--state', type=Path)
    arguments = parser.parse_args()
    if arguments.state:
        directory = arguments.state.resolve()
        if directory.exists() and any(directory.iterdir()):
            parser.error('--state must be a fresh or empty directory')
        run(directory, arguments.output.resolve())
    else:
        with tempfile.TemporaryDirectory(prefix='studio-pacing-') as directory:
            run(Path(directory), arguments.output.resolve())
