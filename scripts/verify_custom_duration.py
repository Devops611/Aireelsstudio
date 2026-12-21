"""Real custom-duration HTTP/queue/voice/FFmpeg acceptance check.

Creates an isolated local account and renders a 17-second custom video plus a
240-second single-script video. Also verifies that overlong narration fails
without cutting speech or capturing credits. No provider keys are inherited.
Run: python scripts/verify_custom_duration.py --output ./duration-check
"""
import argparse
import hashlib
import http.client
import json
import os
from pathlib import Path
import shutil
import socket
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]

LONG_SCRIPT = ' '.join([
    'Every good video begins with a clear idea. Before choosing colors, music, or motion, decide what the audience should understand when the final frame appears.',
    'A short announcement may need only a few seconds. A practical explanation needs more room. Choose the time that serves your message, up to four minutes.',
    'Write your story as one complete script. Start with a question that matters, explain the situation, offer useful steps, and close with a clear next action.',
    'Keep the language direct. Use familiar words and specific examples. Read each sentence aloud so that the story sounds natural when someone hears it for the first time.',
    'Now prepare the scenes. The studio divides the script into manageable sections while keeping the words in order. You can review each scene before rendering begins.',
    'Give the opening enough space to establish the idea. Let the middle explain it with useful detail. Reserve a moment at the end for the audience to remember it.',
    'Choose a visual style that supports the message. Consistent colors and simple movement help the viewer follow the story without making the screen feel crowded.',
    'Captions make the spoken words visible. Keep them readable against the background and watch the complete preview to check the timing before sharing your finished video.',
    'Narration takes real time. The renderer creates the voice first and measures its length. A script that cannot fit the chosen duration needs your attention.',
    'You can shorten that script or select a longer duration within the four minute limit. The studio will explain the mismatch instead of cutting the sentence in the middle.',
    'When the voice fits, the remaining time gives each scene room to breathe. The final video uses the chosen duration while preserving the complete spoken story.',
    'Background music can add continuity between scenes. Sound effects can mark a change. Keep their volume low enough that the narration remains easy to understand.',
    'Review the rendered video from beginning to end. Look for clear captions, comfortable pacing, complete narration, and a closing frame that matches your intended message.',
    'Different publishing destinations have different requirements. Check the selected platform before uploading. A longer studio video may need a separate shorter version for a particular destination.',
    'Save the finished video and its captions with your project. Reuse the script when you need another version, then choose a duration that suits the next audience.',
    'You control the story and the time it needs. Start with one idea, keep the words clear, and turn one complete script into a finished video.',
])
SHORT_SCRIPT = ('Choose the length your story needs. Write one complete script, prepare the scenes, '
                'and render a video that keeps every spoken word.')


def probe(path):
    info = json.loads(subprocess.check_output([
        'ffprobe', '-v', 'error', '-show_streams', '-show_format', '-of', 'json', str(path)]))
    packets = json.loads(subprocess.check_output([
        'ffprobe', '-v', 'error', '-select_streams', 'v:0', '-show_packets',
        '-show_entries', 'packet=pts_time,flags', '-of', 'json', str(path)]))['packets']
    video = next(s for s in info['streams'] if s['codec_type'] == 'video')
    audio = next(s for s in info['streams'] if s['codec_type'] == 'audio')
    keyframes = sorted(float(p['pts_time']) for p in packets if 'K' in p['flags'])
    max_gap = max([b - a for a, b in zip(keyframes, keyframes[1:])]
                  + [float(video['duration']) - keyframes[-1], keyframes[0]])
    return {
        'video_codec': video['codec_name'], 'audio_codec': audio['codec_name'],
        'width': video['width'], 'height': video['height'], 'fps': video['r_frame_rate'],
        'video_frames': int(video['nb_frames']), 'video_packets': len(packets),
        'video_duration': float(video['duration']), 'container_duration': float(info['format']['duration']),
        'audio_duration': float(audio['duration']), 'audio_channels': audio['channels'],
        'audio_sample_rate': int(audio['sample_rate']), 'keyframe_count': len(keyframes),
        'max_keyframe_gap_seconds': round(max_gap, 6), 'bytes': path.stat().st_size,
        'sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
    }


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
        conn = http.client.HTTPConnection('127.0.0.1', port, timeout=30)
        try:
            conn.request('GET' if body is None else 'POST', path,
                         body=None if body is None else json.dumps(body).encode(), headers={
                             'Content-Type': 'application/json', 'Origin': origin,
                             'Cookie': cookie, **(headers or {})})
            response = conn.getresponse()
            raw = response.read()
            value = json.loads(raw) if 'application/json' in response.getheader('Content-Type', '') else raw
            if response.status != expected:
                raise AssertionError((path, response.status, value))
            return value, response.headers
        finally:
            conn.close()

    def wait_job(pid):
        started = time.monotonic()
        last_log = -10
        while time.monotonic() - started < 1800:
            items = call('/api/projects')[0]
            job = next(p for p in items if p['id'] == pid)
            elapsed = time.monotonic() - started
            if elapsed - last_log >= 10:
                print(json.dumps({'event': 'render_progress', 'target': job.get('target_seconds'),
                                  'status': job['status'], 'progress': job.get('progress'),
                                  'elapsed_seconds': round(elapsed, 1)}), flush=True)
                last_log = elapsed
            if job['status'] in ('ready', 'failed', 'cancelled'):
                return job
            time.sleep(.5)
        raise RuntimeError('Acceptance render exceeded 1800 seconds')

    started = time.monotonic()
    with (state / 'gateway.log').open('wb') as log:
        proc = subprocess.Popen([sys.executable, str(ROOT / 'gateway.py')], cwd=ROOT,
                                env=environment, stdin=subprocess.DEVNULL, stdout=log, stderr=log)
        try:
            for _ in range(150):
                if proc.poll() is not None:
                    raise RuntimeError('Gateway did not start: ' + (state / 'gateway.log').read_text()[-2000:])
                try:
                    call('/readyz')
                    break
                except OSError:
                    time.sleep(.1)
            else:
                raise RuntimeError('Gateway readiness timed out')
            _, headers = call('/auth/register', {
                'email': 'duration-acceptance@example.test', 'password': 'local-duration-test-123456'})
            cookie = headers['Set-Cookie'].split(';', 1)[0]
            owner = call('/auth/me')[0]['id']
            limits = call('/api/video/capabilities')[0]
            assert limits['max_duration_seconds'] == 240
            # The account can cover the complete long script's actual scene quote.
            call('/api/billing/sandbox', {'plan': 'pro'})
            before = call('/api/billing')[0]
            outputs = []
            total_cost = 0
            for seconds, script in ((17, SHORT_SCRIPT), (240, LONG_SCRIPT)):
                prepared = call('/api/script/prepare', {'script': script, 'target_seconds': seconds})[0]
                narration = '\n'.join(scene['narration'] for scene in prepared['scenes'])
                assert ''.join(narration.split()) == ''.join(script.split())
                board = prepared['scenes']
                for index, scene in enumerate(board):
                    scene['visual'] = ('orbit', 'grid', 'pulse')[index % 3]
                    scene['transition'] = ('fade', 'slide', 'zoom')[index % 3]
                payload = {
                    'title': 'One script, ' + str(seconds) + ' seconds', 'style': 'cinematic',
                    'script': narration, 'storyboard': board, 'target_seconds': seconds,
                    'language': 'en', 'voice_provider': 'offline', 'caption_mode': 'karaoke',
                    'music': True, 'sfx': True, 'music_volume': .65,
                }
                quote = call('/api/projects/quote', payload)[0]
                job = call('/api/projects', payload, expected=201,
                           headers={'Idempotency-Key': 'duration-acceptance-' + str(seconds)})[0]
                total_cost += quote['credits']
                result = wait_job(job['id'])
                assert result['status'] == 'ready', result
                path = state / owner / 'projects' / job['id']
                video = path / 'video.mp4'
                media = probe(video)
                assert (media['width'], media['height'], media['fps']) == (1080, 1920, '30/1'), media
                assert (media['video_codec'], media['audio_codec']) == ('h264', 'aac'), media
                assert media['video_frames'] == media['video_packets'] == seconds * 30, media
                assert abs(media['video_duration'] - seconds) < .0001, media
                assert abs(media['container_duration'] - seconds) < .0001, media
                assert media['audio_duration'] <= seconds, media
                assert abs(media['audio_duration'] - seconds) <= 1 / 48000, media
                assert media['max_keyframe_gap_seconds'] <= 2.000001, media
                assert result['target_seconds'] == seconds and result['actual_frames'] == seconds * 30, result
                assert abs(sum(result['actual_durations']) - seconds) < .0001, result
                manifest = json.loads((path / 'scene-manifest.json').read_text())
                assert manifest['target_seconds'] == seconds and manifest['actual_frames'] == seconds * 30
                assert manifest['scenes'][-1]['end_frame'] == seconds * 30
                assert [s['text'] for s in manifest['scenes']] == result['scenes']
                srt = (path / 'captions.srt').read_text()
                captions_text = ' '.join(line for line in srt.splitlines()
                                         if line and not line.isdigit() and '-->' not in line)
                assert captions_text.split() == script.split(), 'The SRT lost narration words'
                received, range_headers = call('/projects/' + job['id'] + '/video.mp4', expected=206,
                                               headers={'Range': 'bytes=0-31'})
                assert len(received) == 32 and range_headers['Content-Range'].startswith('bytes 0-31/')
                name = 'AI-Reels-Studio-v2.2-' + str(seconds) + 's-Demo'
                shutil.copyfile(video, output / (name + '.mp4'))
                shutil.copyfile(path / 'captions.srt', output / (name + '.srt'))
                shutil.copyfile(path / 'scene-manifest.json', output / (name + '-manifest.json'))
                (output / (name + '-script.txt')).write_text(script, encoding='utf-8')
                outputs.append({'requested_seconds': seconds, 'scene_count': quote['scenes'],
                                'credit_cost': quote['credits'], 'complete_script_and_captions': True,
                                'timing': {k: result.get(k) for k in ('duration', 'actual_frames', 'fps',
                                    'narration_seconds', 'timing_mode', 'container_duration')}, 'media': media})
                print(json.dumps({'event': 'render_verified', 'seconds': seconds, 'media': media}), flush=True)

            # Measured speech cannot fit in one second; the worker must fail it
            # before visual rendering, and release its credit reservation.
            long_speech = ('This sentence contains enough spoken words that one second is too short '
                           'to read the whole message without losing part of the story.')
            invalid = {'script': long_speech, 'target_seconds': 1, 'style': 'minimal',
                       'voice_provider': 'offline'}
            bad_job = call('/api/projects', invalid, expected=201)[0]
            failed = wait_job(bad_job['id'])
            assert failed['status'] == 'failed', failed
            assert not (state / owner / 'projects' / bad_job['id'] / 'video.mp4').exists()
            assert 'second' in failed.get('error', '').lower(), failed
            after = call('/api/billing')[0]
            assert after['reserved'] == 0, after
            assert after['used'] - before['used'] == total_cost, after
            assert before['available'] - after['available'] == total_cost, after
            receipt = {
                'release': '2.2.0', 'result': 'passed', 'database': 'sqlite',
                'pipeline': 'real HTTP → durable queue → offline speech → FFmpeg → authenticated download',
                'external_provider_calls': 0, 'live_charges': 0, 'real_social_posts': 0,
                'maximum_supported_video_seconds': 240, 'outputs': outputs,
                'unfit_narration': {'status': failed['status'], 'message': failed.get('error'),
                                    'output_video_created': False, 'credits_captured': 0},
                'credits': {'captured': total_cost, 'reserved_after_completion': after['reserved']},
                'elapsed_seconds': round(time.monotonic() - started, 2),
            }
            (output / 'custom-duration-validation.json').write_text(json.dumps(receipt, indent=2), encoding='utf-8')
            print(json.dumps(receipt, indent=2), flush=True)
            return receipt
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=15)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=5)


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--state', type=Path)
    args = parser.parse_args()
    if args.state:
        state = args.state.resolve()
        if state.exists() and any(state.iterdir()):
            parser.error('--state must be a fresh or empty directory')
        run(state, args.output.resolve())
    else:
        with tempfile.TemporaryDirectory(prefix='studio-duration-') as directory:
            run(Path(directory), args.output.resolve())
