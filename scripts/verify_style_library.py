#!/usr/bin/env python3
"""Real local API/worker acceptance for the v2.7 scene style library.

Renders identical narration twice through the authenticated application. Only
two explicit scene palettes change; a reference-only scene and an unselected
scene must retain their exact decoded pixels. Audio must be byte-identical
after AAC decoding. No external providers, native recipe builds or social
publication are used. The video remains subject to editorial review.
"""
import argparse
import copy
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
from verify_visual_sync import first_frames_visible, pcm
from visual_sync import validate_report


def sampled_pixels(path, scene_rows):
    indexes = [row['start_frame'] + min(12, row['end_frame'] - row['start_frame'] - 1)
               for row in scene_rows]
    expression = '+'.join(f'eq(n\\,{index})' for index in indexes)
    raw = subprocess.check_output([
        'ffmpeg', '-nostdin', '-v', 'error', '-i', str(path), '-vf',
        f'select={expression},scale=270:480', '-fps_mode', 'vfr', '-threads', '1',
        '-pix_fmt', 'rgb24', '-f', 'rawvideo', '-'], stderr=subprocess.PIPE)
    frames = np.frombuffer(raw, dtype=np.uint8).reshape(-1, 480, 270, 3)
    assert len(frames) == len(indexes)
    return indexes, frames


def run(output):
    output.mkdir(parents=True, exist_ok=True)
    harness = V20HTTP(methodName='runTest')
    harness.setUp()
    started = time.monotonic()
    report = {'release': '2.7.0', 'result': 'running', 'renders': [],
              'external_provider_calls': False, 'live_publication': False,
              'native_recipe_geometry_rendered': False,
              'semantic_alignment_automatically_proved': False,
              'exact_word_alignment_measured': False}
    try:
        harness.restart(LOCAL_RENDER_WORKERS='1', RENDER_POLL_SECONDS='.1',
                        RENDER_TIMEOUT_SECONDS='1800')
        user = harness.register('style-acceptance', verified=True)
        def request(code, path, payload=None, **kwargs):
            return harness.expect(code, path, payload, user=user, **kwargs)
        capabilities = request(200, '/api/video/capabilities')
        assert capabilities['max_duration_seconds'] == 240
        catalog = request(200, '/api/style-library?limit=24')
        assert catalog['catalog_total'] == 630 and catalog['total'] == 630
        assert len(catalog['families']) == 15
        detail = request(200, '/api/style-library/603')
        assert detail['title'] == 'Grey clay render'
        base = [
            {'narration': 'Start with one clear idea and give your story a purpose.',
             'visual_kind': 'idea', 'headline': 'One idea. A clear story.'},
            {'narration': 'Choose the model that fits your task and connect it to your studio.',
             'visual_kind': 'model', 'headline': 'Choose your model'},
            {'narration': 'Listen to the narration while the waveform follows the actual voice.',
             'visual_kind': 'voice', 'headline': 'Let the voice lead'},
            {'narration': 'Review your video, then choose when to publish it.',
             'visual_kind': 'publishing', 'headline': 'Review before publishing'},
        ]
        selected = copy.deepcopy(base)
        selected[0].update(style_recipe_id=503, style_recipe_mode='palette')
        selected[1].update(style_recipe_id=603, style_recipe_mode='palette')
        selected[2].update(style_recipe_id=537, style_recipe_mode='reference')
        videos, projects = {}, {}
        for name, board in (('Style-Control', base), ('Style-Library-Demo', selected)):
            print(f'Rendering {name} through the local application.', flush=True)
            spec = {'title': 'v2.7 '+name, 'script': '\n'.join(row['narration'] for row in board),
                    'storyboard': board, 'target_seconds': 30, 'pacing_mode': 'natural',
                    'style': 'cinematic', 'language': 'en', 'voice_provider': 'offline',
                    'voice_gender': 'female', 'alignment': 'native', 'caption_mode': 'karaoke',
                    'music': True, 'sfx': True, 'speed': 0}
            prepared = request(200, '/api/script/prepare', spec)
            assert [row['narration'] for row in prepared['scenes']] == [row['narration'] for row in base]
            for original, row in zip(board, prepared['scenes']):
                if 'style_recipe_id' in original:
                    assert row['style_review']['id'] == original['style_recipe_id']
                    assert row['style_review']['narration'] == original['narration']
                    assert row['style_review']['geometry_applied'] is False
                else:
                    assert 'style_review' not in row
            quote = request(200, '/api/projects/quote', spec)
            assert quote['credits'] == 4
            headers = {'Idempotency-Key': 'v26-acceptance-'+name.lower()}
            job = request(201, '/api/projects', spec, headers=headers)
            assert request(201, '/api/projects', spec, headers=headers)['id'] == job['id']
            deadline = time.monotonic() + 600
            while time.monotonic() < deadline:
                job = next(row for row in request(200, '/api/projects') if row['id'] == job['id'])
                if job['status'] == 'ready':
                    break
                if job['status'] == 'failed':
                    raise AssertionError(job['error'])
                time.sleep(.25)
            else:
                raise RuntimeError('Style acceptance render timed out')
            validate_report(job['visual_sync'], job)
            assert job['scenes'] == [row['narration'] for row in base]
            rows = job['visual_sync']['scenes']
            assert [row['kind'] for row in rows] == [row['visual_kind'] for row in base]
            assert all(row['caption_mode'] == 'plain' and row['timing_precision'] == 'estimated' for row in rows)
            prefix = 'AI-Reels-Studio-v2.7-'+name
            manifest = None
            for original, suffix in (('video.mp4', '.mp4'), ('captions.srt', '.srt'),
                                     ('scene-manifest.json', '-manifest.json'), ('project.json', '-project.json')):
                data = request(200, '/projects/'+job['id']+'/'+original)
                if original == 'scene-manifest.json':
                    manifest = data
                (output / (prefix+suffix)).write_bytes(data if isinstance(data, bytes)
                    else json.dumps(data, indent=2, ensure_ascii=False).encode())
            assert manifest['schema'] == 'ai-reels-studio.scene-manifest.v2.7'
            assert manifest['visual_sync'] == job['visual_sync']
            video = output / (prefix+'.mp4')
            media = probe(video)
            assert (media['width'], media['height'], media['fps']) == (1080, 1920, '30/1')
            assert (media['video_codec'], media['audio_codec']) == ('h264', 'aac')
            assert (media['audio_sample_rate'], media['audio_channels']) == (48000, 2)
            assert media['max_keyframe_gap_seconds'] <= 2.000001
            assert media['video_frames'] == job['actual_frames'] <= 900
            srt = (output / (prefix+'.srt')).read_text()
            caption_text = ' '.join(' '.join(block.splitlines()[2:]) for block in srt.strip().split('\n\n'))
            assert caption_text.split() == ' '.join(job['scenes']).split()
            decoded_audio = pcm(video)
            samples = np.frombuffer(decoded_audio, dtype='<i2').astype(float)
            rms = float(np.sqrt(np.mean(samples*samples))) / 32768
            assert rms > .001
            report['renders'].append({
                'name': name, 'probe': media, 'narration_text_preserved': True,
                'caption_words_preserved': True,
                'audio_rms_dbfs': round(20*np.log10(rms), 3),
                'decoded_audio_sha256': hashlib.sha256(decoded_audio).hexdigest(),
                'boundary_subject_visibility': first_frames_visible(video, rows),
                'style_receipts': [row.get('style_reference') for row in rows],
                'files': {file.name: {'bytes': file.stat().st_size,
                                    'sha256': hashlib.sha256(file.read_bytes()).hexdigest()}
                          for file in output.glob(prefix+'*')},
            })
            videos[name], projects[name] = video, job
            print(f'{name}: {media["video_frames"]} frames, {media["video_duration"]} seconds, audio present.', flush=True)
        control = projects['Style-Control']
        actual = projects['Style-Library-Demo']
        assert control['scene_timing'] == actual['scene_timing']
        assert pcm(videos['Style-Control']) == pcm(videos['Style-Library-Demo'])
        indexes, before = sampled_pixels(videos['Style-Control'], control['visual_sync']['scenes'])
        _, after = sampled_pixels(videos['Style-Library-Demo'], actual['visual_sync']['scenes'])
        checks = []
        for index, (a, b, row) in enumerate(zip(before, after, actual['visual_sync']['scenes'])):
            same = bool(np.array_equal(a, b))
            palette_expected = index < 2
            assert same is not palette_expected
            reference = row.get('style_reference')
            if reference:
                assert reference['palette_applied'] is palette_expected
                assert reference['geometry_applied'] is False
                color = reference['background']
            else:
                color = '101124'
            # Corner region contains flat background, never headline/captions.
            measured_rgb = np.median(b[4:14, 4:14], axis=(0, 1))
            expected_rgb = np.array([int(color[start:start+2], 16) for start in (0, 2, 4)])
            assert np.max(np.abs(measured_rgb-expected_rgb)) <= 6
            checks.append({'scene': index+1, 'sampled_frame': indexes[index],
                           'mode': reference['mode'] if reference else 'unselected',
                           'same_pixels_as_control': same,
                           'expected_background': color, 'measured_rgb': measured_rgb.tolist()})
        billing = request(200, '/api/billing')
        assert billing['used'] == 8 and billing['reserved'] == 0
        assert not harness.outbound_marker.exists()
        report.update(result='passed', elapsed_seconds=round(time.monotonic()-started, 3),
                      catalog={'count': 630, 'families': 15, 'source_revision': catalog['source_revision']},
                      decoded_audio_identical=True, scene_timing_identical=True,
                      per_scene_palette_checks=checks,
                      billing={'used_sandbox_credits': billing['used'], 'reserved': billing['reserved']})
        (output / 'style-library-validation.json').write_text(json.dumps(report, indent=2)+'\n')
        return report
    finally:
        harness.doCleanups()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path, required=True)
    options = parser.parse_args()
    result = run(options.output.resolve())
    print(json.dumps({key: result[key] for key in ('release', 'result', 'elapsed_seconds', 'decoded_audio_identical', 'billing')}))
