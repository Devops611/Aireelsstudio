#!/usr/bin/env python3
"""Real authenticated API/queue/FFmpeg acceptance for v2.5 presentation.

No external model, paid service, GPU or social publication is involved. Uses
the same local English offline voice as the earlier demos. Optional baseline
paths verify that changing presentation did not change the old demo's audio.
"""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import time

import numpy as np

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from test_v20_http import V20HTTP
from verify_custom_duration import probe
from visual_sync import validate_report


def pcm(path):
    return subprocess.check_output(['ffmpeg', '-nostdin', '-v', 'error', '-i', str(path),
        '-map', '0:a:0', '-f', 's16le', '-ac', '2', '-ar', '48000', '-'], stderr=subprocess.PIPE)


def first_frames_visible(path, rows):
    """Engineering pixel gate, separate from the human visual review."""
    selected = sorted({row['start_frame'] for row in rows} |
                      {row['narration_end_frame'] - 1 for row in rows})
    expression = '+'.join(f'eq(n\\,{index})' for index in selected)
    raw = subprocess.check_output(['ffmpeg', '-nostdin', '-v', 'error', '-i', str(path),
          '-vf', f'select={expression},scale=270:480', '-fps_mode', 'vfr', '-threads', '1',
          '-pix_fmt', 'rgb24', '-f', 'rawvideo', '-'], stderr=subprocess.PIPE)
    frames = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 480, 270, 3)
    assert len(frames) == len(selected)
    evidence = []
    for index, image in zip(selected, frames):
        # Subject area, excluding header and subtitle text.
        body = image[150:315, 25:245]
        contrast = int(body.max(axis=2).max()) - int(np.median(body.max(axis=2)))
        assert contrast >= 40, (index, contrast)
        evidence.append({'frame': index, 'subject_contrast': contrast})
    return evidence


def run(output, baseline_natural=None, baseline_exact=None):
    output.mkdir(parents=True, exist_ok=True)
    h = V20HTTP(methodName='runTest')
    h.setUp()
    report = {'release': '2.5.0', 'result': 'running',
              'scope': 'real authenticated local API, worker, PCM, captions and encoded media',
              'external_provider_calls': False, 'live_publication': False,
              'semantic_match_automatically_verified': False,
              'word_alignment_reference_measured': False, 'renders': []}
    started = time.monotonic()
    try:
        h.restart(LOCAL_RENDER_WORKERS='1', RENDER_POLL_SECONDS='.1', RENDER_TIMEOUT_SECONDS='1800')
        user = h.register('visual-acceptance', verified=True)
        def request(code, path, payload=None, **kwargs):
            return h.expect(code, path, payload, user=user, **kwargs)
        caps = request(200, '/api/video/capabilities')
        assert caps['default_pacing_mode'] == 'natural'
        assert caps['max_duration_seconds'] == 240
        same_script = [
            {'narration': 'Connection ready. Turn one clear idea into a video.', 'transition': 'fade', 'visual': 'orbit'},
            {'narration': 'Choose your own model and keep the complete narration.', 'transition': 'slide', 'visual': 'grid'},
        ]
        authored = [
            {'narration': 'Start with one clear idea and give your story a purpose.',
             'visual_kind': 'idea', 'headline': 'One idea. A clear story.'},
            {'narration': 'Choose the model that fits your task and connect it to your studio.',
             'visual_kind': 'model', 'headline': 'Choose your model'},
            {'narration': 'Listen to the narration while the waveform follows the actual voice.',
             'visual_kind': 'voice', 'headline': 'Let the voice lead'},
            {'narration': 'Review your video, then choose when to publish it.',
             'visual_kind': 'publishing', 'headline': 'Review before publishing'},
        ]
        cases = [('Same-Script-Natural', 'natural', 17, 'neon', same_script, baseline_natural),
                 ('Same-Script-Exact', 'exact', 17, 'cinematic', same_script, baseline_exact),
                 ('Storyboard-Demo', 'natural', 30, 'cinematic', authored, None)]
        for name, mode, target, style, board, baseline in cases:
            print(f'Rendering {name}: complete narration, {target}s {mode}.', flush=True)
            spec = {'title': 'v2.5 ' + name, 'script': '\n'.join(s['narration'] for s in board),
                    'storyboard': board, 'target_seconds': target, 'pacing_mode': mode,
                    'style': style, 'language': 'en', 'voice_provider': 'offline',
                    'voice_gender': 'female', 'alignment': 'native', 'caption_mode': 'karaoke',
                    'music': True, 'sfx': True, 'speed': 0}
            prepared = request(200, '/api/script/prepare', spec)
            assert all('visual_review' in s for s in prepared['scenes'])
            quote = request(200, '/api/projects/quote', spec)
            assert quote['credits'] == len(board)
            key = {'Idempotency-Key': 'v25-acceptance-' + name.lower()}
            job = request(201, '/api/projects', spec, headers=key)
            replay = request(201, '/api/projects', spec, headers=key)
            assert replay['id'] == job['id']
            deadline = time.monotonic() + 600
            while time.monotonic() < deadline:
                job = next(p for p in request(200, '/api/projects') if p['id'] == job['id'])
                if job['status'] == 'ready':
                    break
                if job['status'] == 'failed':
                    raise AssertionError(job['error'])
                time.sleep(.25)
            else:
                raise RuntimeError('Visual acceptance render timed out')
            report_rows = job['visual_sync']['scenes']
            validate_report(job['visual_sync'], job)
            assert job['scenes'] == [s['narration'] for s in board]
            assert all(s['caption_mode'] == 'plain' and s['timing_precision'] == 'estimated' for s in report_rows)
            assert all(s['kind'] == b['visual_kind'] for s, b in zip(report_rows, board) if 'visual_kind' in b)
            prefix = 'AI-Reels-Studio-v2.5-' + name
            for original, suffix in (('video.mp4', '.mp4'), ('captions.srt', '.srt'),
                                     ('scene-manifest.json', '-manifest.json'), ('project.json', '-project.json')):
                data = request(200, '/projects/' + job['id'] + '/' + original)
                (output / (prefix + suffix)).write_bytes(data if isinstance(data, bytes)
                    else json.dumps(data, indent=2, ensure_ascii=False).encode())
            video = output / (prefix + '.mp4')
            srt = (output / (prefix + '.srt')).read_text()
            caption_text = ' '.join(' '.join(block.splitlines()[2:])
                                    for block in srt.strip().split('\n\n'))
            assert caption_text.split() == ' '.join(job['scenes']).split()
            media = probe(video)
            assert (media['width'], media['height'], media['fps']) == (1080, 1920, '30/1')
            assert (media['video_codec'], media['audio_codec']) == ('h264', 'aac')
            assert media['max_keyframe_gap_seconds'] <= 2.000001
            assert media['video_frames'] == job['actual_frames']
            if mode == 'exact':
                assert media['video_frames'] == target * 30
            else:
                assert 30 <= media['video_frames'] <= target * 30
            audio = pcm(video)
            values = np.frombuffer(audio, dtype='<i2').astype(float)
            rms = float(np.sqrt(np.mean(values * values))) / 32768
            assert rms > .001
            comparison = None
            if baseline:
                before = pcm(baseline)
                comparison = {'baseline': Path(baseline).name,
                              'decoded_audio_identical': before == audio,
                              'baseline_decoded_sha256': hashlib.sha256(before).hexdigest(),
                              'new_decoded_sha256': hashlib.sha256(audio).hexdigest()}
                assert comparison['decoded_audio_identical'], comparison
            frames = first_frames_visible(video, report_rows)
            report['renders'].append({'name': name, 'mode': mode,
                'target_seconds': target, 'probe': media,
                'narration_text_preserved': True,
                'source_pcm_preservation': 'checked by renderer regression tests; worker intermediates are cleaned after completion',
                'caption_words_preserved': True,
                'visual_subjects': [r['kind'] for r in report_rows],
                'hold_ratio': job['visual_sync']['hold_ratio'],
                'audio_rms_dbfs': round(20 * np.log10(rms), 3),
                'boundary_subject_visibility': frames, 'baseline_comparison': comparison,
                'files': {p.name: {'bytes': p.stat().st_size,
                                  'sha256': hashlib.sha256(p.read_bytes()).hexdigest()}
                          for p in output.glob(prefix + '*')}})
            print(f'{name}: {media["video_frames"]} frames, {media["container_duration"]}s, subjects {[r["kind"] for r in report_rows]}.', flush=True)
        bill = request(200, '/api/billing')
        assert bill['used'] == 8 and bill['reserved'] == 0
        assert not h.outbound_marker.exists()
        report.update(result='passed', elapsed_seconds=round(time.monotonic() - started, 3),
                      billing={'used_sandbox_credits': bill['used'], 'reserved': bill['reserved']})
        (output / 'visual-sync-validation.json').write_text(json.dumps(report, indent=2) + '\n')
        return report
    finally:
        h.doCleanups()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--baseline-natural', type=Path)
    parser.add_argument('--baseline-exact', type=Path)
    options = parser.parse_args()
    result = run(options.output.resolve(), options.baseline_natural, options.baseline_exact)
    print(json.dumps({k: result[k] for k in ('release', 'result', 'elapsed_seconds', 'billing')}))
