"""Owned media, immutable queue bindings and actual narrated visual composition."""
from __future__ import annotations

from contextlib import contextmanager
import copy
import hashlib
import json
import math
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest import mock
import wave

import numpy as np

import engine
import hyperframes_adapter
import projects
import render_queue
import studio_media as media
import timeline
import visual_composer
import visual_sync
import voice


def ffmpeg(*arguments):
    return subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-y', *map(str, arguments)],
                          check=True, capture_output=True).stdout


def request(asset_id, **scene_fields):
    text = 'Keep this complete narration in the finished video.'
    return {'title': 'Imported media test', 'script': text, 'target_seconds': 4,
            'pacing_mode': 'exact', 'style': 'minimal', 'language': 'en',
            'voice_provider': 'offline', 'voice_gender': 'female', 'speed': 0,
            'alignment': 'native', 'caption_mode': 'plain', 'voice_volume': 1,
            'music': False, 'sfx': False, 'music_volume': 0,
            'storyboard': [{'narration': text, 'media_asset_id': asset_id, **scene_fields}]}


class ImportedMediaFixtures(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fixtures = tempfile.TemporaryDirectory()
        folder = Path(cls.fixtures.name)
        image = folder / 'image.png'
        clip = folder / 'source.mp4'
        ffmpeg('-f', 'lavfi', '-i', 'color=c=0x1D78B2:s=320x180',
               '-frames:v', '1', '-threads', '1', image)
        ffmpeg('-f', 'lavfi', '-i', 'testsrc2=size=320x180:rate=30:duration=0.6',
               '-f', 'lavfi', '-i', 'sine=frequency=1000:sample_rate=48000:duration=0.6',
               '-c:v', 'libx264', '-threads', '1', '-preset', 'ultrafast',
               '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-shortest', clip)
        cls.image_bytes, cls.video_bytes = image.read_bytes(), clip.read_bytes()

    @classmethod
    def tearDownClass(cls):
        cls.fixtures.cleanup()

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.uid = 'a' * 32

    def image(self, name='chosen.png'):
        return media.upload(self.root, self.uid, self.image_bytes, name)

    def video(self):
        return media.upload(self.root, self.uid, self.video_bytes, 'chosen.mp4', 'video')


class ImportedMediaContract(ImportedMediaFixtures):
    def test_real_decoded_upload_has_immutable_identity_and_owned_listing(self):
        first, second = self.image(), self.image()
        self.assertNotEqual(first['id'], second['id'])
        self.assertEqual((first['kind'], first['width'], first['height']), ('image', 320, 180))
        self.assertEqual(first['sha256'], hashlib.sha256(self.image_bytes).hexdigest())
        self.assertEqual(media.path(self.root, self.uid, first['id']).read_bytes(), self.image_bytes)
        self.assertEqual(len(media.listing(self.root, self.uid)), 2)
        self.assertEqual(media.listing(self.root, 'b' * 32), [])
        for operation in (media.get, media.path):
            with self.assertRaises(FileNotFoundError):
                operation(self.root, 'b' * 32, first['id'])

    def test_signature_size_kind_filename_and_decoder_failures_leave_no_asset(self):
        invalid = [(b'', 'empty.png', 'auto'), (b'<svg/>', 'photo.png', 'image'),
                   (b'#EXTM3U\nhttps://example.test/video', 'remote.mp4', 'video'),
                   (b'\x89PNG\r\n\x1a\ninvalid', 'broken.png', 'image'),
                   (self.image_bytes, 'wrong.mp4', 'video'),
                   (self.image_bytes, 'bad\x00name.png', 'image')]
        for raw, name, kind in invalid:
            with self.subTest(name=name), self.assertRaises(ValueError):
                media.upload(self.root, self.uid, raw, name, kind)
        with mock.patch.object(media, 'MAX_BYTES', len(self.image_bytes) - 1), self.assertRaises(ValueError):
            self.image()
        self.assertEqual(media.listing(self.root, self.uid), [])
        self.assertFalse(list((self.root / self.uid / 'media').glob('.incoming-*')))

    def test_authorization_is_rechecked_after_analysis_before_publication(self):
        calls = []
        @contextmanager
        def denied():
            calls.append('authorization')
            raise PermissionError('Workspace membership changed')
            yield
        with self.assertRaises(PermissionError):
            media.upload(self.root, self.uid, self.image_bytes, 'image.png', authorize=denied)
        self.assertEqual(calls, ['authorization'])
        self.assertEqual(media.listing(self.root, self.uid), [])

    def test_scene_fields_are_strict_and_absent_fields_keep_legacy_shape(self):
        asset = self.image()
        valid = media.scene_fields({'media_asset_id': asset['id']})
        self.assertEqual(valid, {'media_asset_id': asset['id'], 'media_fit': 'cover', 'media_start': 0.0})
        self.assertEqual(media.scene_fields({}), {})
        invalid = [{'media_fit': 'cover'}, {'media_start': 0}, {'media_asset_id': '../../secret'},
                   {'media_asset_id': None}, {'media_asset_id': asset['id'], 'media_fit': 'stretch'}]
        invalid += [{'media_asset_id': asset['id'], 'media_start': value}
                    for value in (True, None, -1, float('nan'), float('inf'), 241, '1')]
        for fields in invalid:
            with self.subTest(fields=repr(fields)), self.assertRaises(ValueError):
                timeline.validate([fields], 1, 4)

    def test_start_requires_source_content_and_images_start_at_zero(self):
        still, video = self.image(), self.video()
        self.assertTrue(video['has_audio'])
        self.assertAlmostEqual(video['duration'], .6, places=3)
        with self.assertRaises(ValueError):
            projects.validate(self.root, self.uid, request(still['id'], media_start=.1))
        with self.assertRaises(ValueError):
            projects.validate(self.root, self.uid, request(video['id'], media_start=.59))
        spec = projects.validate(self.root, self.uid, request(video['id'], media_start=.1))
        self.assertEqual(spec['storyboard'][0]['media_start'], .1)

    def test_preparation_and_quote_preserve_narration_and_resolve_owned_media(self):
        asset = self.image()
        body = request(asset['id'], visual='cube3d', media_fit='contain')
        body['media_assets'] = {'forged': {'path': '/etc/passwd'}}
        prepared = projects.prepare_script(body, self.root, self.uid)
        scene = prepared['scenes'][0]
        self.assertEqual(scene['narration'], body['script'])
        self.assertEqual(scene['media_review']['sha256'], asset['sha256'])
        self.assertEqual(scene['visual_review']['kind'], 'imported_media')
        self.assertIs(scene['visual_review']['needs_review'], True)
        self.assertEqual(projects.quote(self.root, self.uid, body)['credits'], 1)
        project = projects.validate(self.root, self.uid, body)
        self.assertEqual(set(project['media_assets']), {asset['id']})
        self.assertNotIn('path', json.dumps(project))
        with self.assertRaisesRegex(ValueError, 'unavailable in this workspace'):
            projects.prepare_script(body, self.root, 'b' * 32)

    def test_queue_identity_binds_asset_framing_and_start_without_changing_old_projects(self):
        asset = self.video()
        body = request(asset['id'])
        original = projects.validate(self.root, self.uid, body)
        keys = []
        for update in ({}, {'media_fit': 'contain'}, {'media_start': .1}):
            modified = copy.deepcopy(body)
            modified['storyboard'][0].update(update)
            canonical = render_queue._canonical_project(projects.validate(self.root, self.uid, modified))
            keys.append(render_queue._request_hash(canonical))
        self.assertEqual(len(set(keys)), 3)
        self.assertEqual(render_queue._canonical_project(original)['media_assets'], original['media_assets'])
        original.pop('media_assets')
        with self.assertRaises(ValueError):
            render_queue._canonical_project(original)
        old = render_queue._canonical_project({'scenes': ['A complete sentence.'], 'target_seconds': 5})
        self.assertNotIn('media_assets', old)

    def test_stage_rejects_crossworkspace_tampering_and_symlinks(self):
        asset = self.image()
        spec = projects.validate(self.root, self.uid, request(asset['id']))
        attempt = self.root / 'attempt'
        attempt.mkdir()
        with self.assertRaises(FileNotFoundError):
            media.stage(self.root, 'b' * 32, spec, attempt)
        source = media.path(self.root, self.uid, asset['id'])
        changed = bytearray(source.read_bytes())
        changed[-1] ^= 1
        source.write_bytes(changed)
        with self.assertRaisesRegex(ValueError, 'damaged'):
            media.stage(self.root, self.uid, spec, attempt)
        self.assertEqual(list(attempt.iterdir()), [])
        source.unlink()
        source.symlink_to(Path(self.fixtures.name) / 'image.png')
        with self.assertRaises(ValueError):
            media.path(self.root, self.uid, asset['id'])

    def test_binding_cannot_invent_paths_extra_sources_or_unbounded_metadata(self):
        asset = self.image()
        spec = projects.validate(self.root, self.uid, request(asset['id']))
        for key, value in [('path', '/etc/passwd'), ('duration', float('nan')),
                           ('width', True), ('sha256', '../file'), ('has_audio', 0)]:
            modified = copy.deepcopy(spec)
            modified['media_assets'][asset['id']][key] = value
            with self.subTest(key=key), self.assertRaises(ValueError):
                render_queue._canonical_project(modified)
        modified = copy.deepcopy(spec)
        modified['media_assets']['f' * 32] = dict(spec['media_assets'][asset['id']])
        with self.assertRaises(ValueError):
            render_queue._canonical_project(modified)

    def test_untrusted_filename_is_only_a_display_name(self):
        asset = self.image('../../injected.png')
        self.assertEqual(asset['name'], 'injected.png')
        self.assertEqual(media.path(self.root, self.uid, asset['id']).name, 'source.png')
        self.assertNotIn('injected', str(media.path(self.root, self.uid, asset['id'])))

    def test_imported_video_end_behavior_is_a_bounded_disclosed_hold(self):
        asset = self.video()
        spec = projects.validate(self.root, self.uid, request(asset['id'], media_start=.1))
        receipt = media.receipt(spec, spec['storyboard'][0], 120)
        self.assertEqual(receipt['source_audio'], 'muted')
        self.assertEqual(receipt['end_behavior'], 'freeze_last_frame')
        self.assertEqual(receipt['planned_frozen_tail_seconds'], 3.5)
        self.assertIs(receipt['semantic_match_verified'], False)
        self.assertEqual(receipt['palette_scope'], 'overlay_and_letterbox')


class ImportedMediaRender(ImportedMediaFixtures):

    def test_real_image_and_video_render_preserves_narration_and_mutes_source_audio(self):
        still, clip = self.image(), self.video()
        lines = ['A still image belongs to this scene.', 'Video follows the complete narration.']
        body = request(still['id'])
        body.update(script='\n'.join(lines), storyboard=[
            {'narration': lines[0], 'media_asset_id': still['id'], 'media_fit': 'contain'},
            {'narration': lines[1], 'media_asset_id': clip['id'], 'media_fit': 'cover', 'media_start': .1}])
        project = projects.validate(self.root, self.uid, body)
        attempt = self.root / 'render'
        attempt.mkdir()
        media.stage(self.root, self.uid, project, attempt)
        samples = 33600  # 0.7 seconds per scene.
        signal = (np.sin(np.arange(samples) * 2 * np.pi * 330 / 48000) * 7000).astype('<i2')
        original_pcm = np.repeat(signal[:, None], 2, axis=1).reshape(-1).tobytes()
        def synthesize(text, destination, settings, measure):
            with wave.open(str(destination), 'wb') as audio:
                audio.setparams((2, 2, 48000, 0, 'NONE', 'not compressed'))
                audio.writeframes(original_pcm)
            return .7, voice.estimated_word_timings(text, .7)
        with mock.patch.object(engine, 'synthesize', side_effect=synthesize):
            engine.render_video(project, attempt, projects.STYLES, lambda *_: None)
        self.assertEqual(project['actual_frames'], 120)
        self.assertEqual(project['actual_durations'], [2.0, 2.0])
        self.assertEqual(project['narration_seconds'], 1.4)
        with wave.open(str(attempt / 'narration.wav'), 'rb') as audio:
            for _ in lines:
                self.assertEqual(audio.readframes(samples), original_pcm)
                self.assertFalse(any(audio.readframes(96000 - samples)))
        self.assertEqual([row['kind'] for row in project['visual_sync']['scenes']], ['imported_media'] * 2)
        self.assertEqual(project['visual_sync']['scenes'][1]['media_source']['planned_frozen_tail_seconds'], 1.5)
        visual_sync.validate_report(project['visual_sync'], project)
        for mutate in (lambda row: row.pop('media_source'),
                       lambda row: row['media_source'].update(source_audio='included'),
                       lambda row: row['media_source'].update(sha256='0' * 64),
                       lambda row: row['media_source'].update(semantic_match_verified=0)):
            changed = copy.deepcopy(project['visual_sync'])
            mutate(changed['scenes'][1])
            with self.assertRaises(ValueError):
                visual_sync.validate_report(changed, project)
        decoded = ffmpeg('-i', attempt / 'video.mp4', '-vn', '-ar', '48000', '-ac', '1',
                         '-f', 'f32le', '-c:a', 'pcm_f32le', '-')
        samples_out = np.frombuffer(decoded, dtype='<f4')
        # The imported source contains a loud 1000Hz tone. Only the 330Hz stub
        # narrator should survive in the finished MP4's audible speech window.
        window = samples_out[round(2.1 * 48000):round(2.5 * 48000)]
        spectrum = np.abs(np.fft.rfft(window))
        frequencies = np.fft.rfftfreq(len(window), 1 / 48000)
        voice_power = float(spectrum[np.abs(frequencies - 330) < 10].max())
        source_power = float(spectrum[np.abs(frequencies - 1000) < 10].max())
        self.assertGreater(voice_power, 100)
        self.assertLess(source_power, voice_power / 100)
        # At both later source times the same final video frame fills the art
        # region. Decode an exact sample region; no visual-inspection claim.
        def sample(seconds):
            return ffmpeg('-ss', seconds, '-i', attempt / 'video.mp4', '-frames:v', '1',
                          '-vf', 'crop=20:20:530:950', '-pix_fmt', 'rgb24', '-threads', '1',
                          '-f', 'rawvideo', '-')
        a, b = np.frombuffer(sample(2.9), dtype=np.uint8), np.frombuffer(sample(3.5), dtype=np.uint8)
        self.assertLess(float(np.mean(np.abs(a.astype(float) - b))), 3)
        manifest = attempt / 'scene-manifest.json'
        hyperframes_adapter.export_scene_manifest(project, manifest)
        exported = json.loads(manifest.read_text())
        self.assertEqual(exported['schema'], 'ai-reels-studio.scene-manifest.v2.7')
        self.assertEqual([scene['text'] for scene in exported['scenes']], lines)
        self.assertEqual(set(exported['media_assets']), {still['id'], clip['id']})
        self.assertNotIn(str(self.root), manifest.read_text())


if __name__ == '__main__':
    unittest.main()
