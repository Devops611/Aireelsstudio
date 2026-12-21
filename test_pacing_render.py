"""Natural pacing preserves speech and treats the selected duration as a ceiling."""
from __future__ import annotations

import copy
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
import wave
from unittest import mock

import numpy as np

import duration_render as timing
import engine
from hyperframes_adapter import export_scene_manifest


STYLES = {'minimal': ('F4F4F4', '243447')}


def pcm_fixture(path, samples):
    signal = (np.sin(np.arange(samples) * 2 * np.pi * 330 / timing.SAMPLE_RATE) * 7000).astype('<i2')
    stereo = np.repeat(signal[:, None], 2, axis=1).reshape(-1)
    with wave.open(str(path), 'wb') as output:
        output.setparams((2, 2, timing.SAMPLE_RATE, 0, 'NONE', 'not compressed'))
        output.writeframes(stereo.tobytes())


class PacingAllocation(unittest.TestCase):
    def test_legacy_and_exact_frame_allocations_are_unchanged(self):
        samples = [20640, 32160, 14880]
        exact = timing.allocate_frames(samples, [0, 0, 0], 5)
        automatic = timing.allocate_frames(samples, [0, 0, 0])
        # Golden frame counts from the v2.2 duration fixtures.
        self.assertEqual(exact.scene_frames, (46, 70, 34))
        self.assertEqual(automatic.scene_frames, (30, 37, 26))
        self.assertEqual(exact.receipt()['timing_mode'], 'target')
        self.assertEqual(automatic.receipt()['timing_mode'], 'auto')
        self.assertIsNone(automatic.receipt()['unused_target_seconds'])

    def test_natural_pacing_keeps_the_same_voice_without_allocating_target_surplus(self):
        samples = [20640, 32160, 14880]
        natural = timing.allocate_frames(samples, [0, 0, 0], 5, 'natural')
        longer_maximum = timing.allocate_frames(samples, [0, 0, 0], 240, 'natural')
        self.assertEqual(natural.scene_frames, (30, 37, 26))
        self.assertEqual(longer_maximum.scene_frames, natural.scene_frames)
        receipt = natural.receipt()
        self.assertEqual((receipt['pacing_mode'], receipt['timing_mode']), ('natural', 'natural'))
        self.assertEqual(receipt['duration'], 3.1)
        self.assertEqual(receipt['unused_target_seconds'], 1.9)
        self.assertEqual(receipt['added_hold_seconds'], 1.69)

    def test_natural_has_one_second_floor_but_legacy_auto_keeps_its_previous_rule(self):
        natural = timing.allocate_frames([4800], [0], 240, 'natural')
        self.assertEqual(natural.scene_frames, (30,))
        self.assertEqual(natural.receipt()['added_hold_seconds'], .9)
        self.assertEqual(natural.receipt()['unused_target_seconds'], 239)
        self.assertEqual(timing.allocate_frames([4800], [0]).scene_frames, (20,))

    def test_manual_scene_minimums_remain_binding_in_natural_mode(self):
        natural = timing.allocate_frames([20640, 32160, 14880], [1.5, 0, 0], 5, 'natural')
        self.assertEqual(natural.scene_frames, (45, 37, 26))
        self.assertEqual(natural.total_frames, 108)
        self.assertEqual(natural.receipt()['scene_timing'][0]['duration'], 1.5)
        with self.assertRaises(timing.DurationFitError):
            timing.allocate_frames([4800, 4800], [2, 2], 3, 'natural')

    def test_selected_ceiling_and_global_239_240_241_boundaries(self):
        for limit in (239, 240):
            natural = timing.allocate_frames([timing.SAMPLE_RATE], [limit], limit, 'natural')
            self.assertEqual(natural.total_frames, limit * 30)
            self.assertEqual(natural.receipt()['unused_target_seconds'], 0)
        with self.assertRaises(ValueError):
            timing.allocate_frames([timing.SAMPLE_RATE], [0], 241, 'natural')
        with self.assertRaisesRegex(timing.DurationFitError, '4-minute'):
            timing.allocate_frames([round(239.6 * timing.SAMPLE_RATE)], [0], 240, 'natural')
        with self.assertRaisesRegex(timing.DurationFitError, 'selected maximum duration'):
            timing.allocate_frames([43200], [0], 1, 'natural')
        # The existing exact-mode shorter tail still permits this one-second fit.
        self.assertEqual(timing.allocate_frames([43200], [0], 1).total_frames, 30)

    def test_invalid_modes_and_natural_without_a_selected_ceiling_are_rejected(self):
        for mode in (None, True, 'auto', 'NATURAL', 1):
            with self.subTest(mode=mode), self.assertRaises(ValueError):
                timing.allocate_frames([4800], [0], 1, mode)
        with self.assertRaises(ValueError):
            timing.allocate_frames([4800], [0], None, 'natural')

    def test_measured_hold_receipt_counts_only_added_pcm_padding(self):
        samples = [19001, 34567, 7093]
        for mode, target in (('exact', 7), ('natural', 7), ('exact', None)):
            with self.subTest(mode=mode, target=target):
                plan = timing.allocate_frames(samples, [0, 0, 0], target, mode)
                report = plan.receipt()
                self.assertEqual(sum(scene['frames'] for scene in report['scene_timing']), plan.total_frames)
                self.assertAlmostEqual(math.fsum(scene['duration'] for scene in report['scene_timing']), report['duration'])
                self.assertAlmostEqual(math.fsum(scene['narration_seconds'] for scene in report['scene_timing']),
                                       report['narration_seconds'], delta=.000001)
                self.assertAlmostEqual(math.fsum(scene['added_hold_seconds'] for scene in report['scene_timing']),
                                       report['added_hold_seconds'], delta=.000001)
                for scene, count in zip(report['scene_timing'], samples):
                    self.assertEqual(scene['narration_seconds'], count / timing.SAMPLE_RATE)
                    self.assertAlmostEqual(scene['narration_seconds'] + scene['added_hold_seconds'], scene['duration'])
                    self.assertGreaterEqual(scene['added_hold_seconds'], 0)

    def test_natural_assembly_keeps_every_original_pcm_sample_and_only_adds_zeroes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            paths = [root / 'first.wav', root / 'second.wav']
            counts = [19001, 34567]
            for path, count in zip(paths, counts):
                pcm_fixture(path, count)
            plan = timing.allocate_frames(counts, [1.5, 0], 10, 'natural')
            timing.assemble_narration(root / 'narration.wav', paths, plan)
            with wave.open(str(root / 'narration.wav'), 'rb') as joined:
                self.assertEqual(joined.getnframes(), plan.total_samples)
                for path, count, frames in zip(paths, counts, plan.scene_frames):
                    with wave.open(str(path), 'rb') as original:
                        self.assertEqual(joined.readframes(count), original.readframes(count))
                    self.assertFalse(any(joined.readframes(frames * timing.SAMPLES_PER_FRAME - count)))
                self.assertEqual(joined.readframes(1), b'')

    def test_verifier_uses_natural_ceiling_and_floor_without_weakening_exact_mode(self):
        def probe(frames):
            return {'streams': [
                {'codec_type': 'video', 'nb_read_frames': str(frames), 'r_frame_rate': '30/1',
                 'avg_frame_rate': '30/1', 'duration_ts': frames * 1000, 'time_base': '1/30000', 'start_time': '0'},
                {'codec_type': 'audio', 'duration_ts': frames * 1600, 'time_base': '1/48000'}],
                'format': {'duration': str(frames / 30)}}

        with mock.patch.object(timing.subprocess, 'check_output', return_value=json.dumps(probe(108)).encode()):
            self.assertEqual(timing.verify_output('fixture.mp4', 108, 5, 'natural')['duration'], 3.6)
            with self.assertRaises(timing.OutputTimingError):
                timing.verify_output('fixture.mp4', 108, 5, 'exact')
            with self.assertRaises(timing.OutputTimingError):
                timing.verify_output('fixture.mp4', 108, 3, 'natural')
        with mock.patch.object(timing.subprocess, 'check_output', return_value=json.dumps(probe(29)).encode()), \
             self.assertRaises(timing.OutputTimingError):
            timing.verify_output('fixture.mp4', 29, 1, 'natural')
        too_long = probe(30)
        too_long['format']['duration'] = '1.000001'
        with mock.patch.object(timing.subprocess, 'check_output', return_value=json.dumps(too_long).encode()), \
             self.assertRaises(timing.OutputTimingError):
            timing.verify_output('fixture.mp4', 30, 1, 'natural')

    def test_natural_fit_failure_survives_safe_worker_receipt_roundtrip(self):
        error = timing.DurationFitError(60, 1, 'natural')
        self.assertEqual(timing.failure_message(error.receipt()), str(error))
        self.assertIn('selected maximum duration', timing.failure_message(error.receipt()))
        old_receipt = {'code': 'duration_does_not_fit', 'required_frames': 60, 'target_seconds': 1}
        self.assertIn('selected duration', timing.failure_message(old_receipt))

    def test_natural_rejects_one_audio_sample_over_its_selected_ceiling(self):
        probe = {'streams': [
            {'codec_type': 'video', 'nb_read_frames': '30', 'r_frame_rate': '30/1',
             'avg_frame_rate': '30/1', 'duration_ts': 30000, 'time_base': '1/30000', 'start_time': '0'},
            {'codec_type': 'audio', 'duration_ts': 48001, 'time_base': '1/48000'}],
            'format': {'duration': '1.000000'}}
        with mock.patch.object(timing.subprocess, 'check_output', return_value=json.dumps(probe).encode()):
            with self.assertRaises(timing.OutputTimingError):
                timing.verify_output('fixture.mp4', 30, 1, 'natural')
            # Keep exact mode's pre-existing one-sample matching tolerance.
            self.assertEqual(timing.verify_output('fixture.mp4', 30, 1)['duration'], 1)
        probe['streams'][1]['duration_ts'] = 48000
        with mock.patch.object(timing.subprocess, 'check_output', return_value=json.dumps(probe).encode()):
            self.assertEqual(timing.verify_output('fixture.mp4', 30, 1, 'natural')['duration'], 1)


@unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'Local FFmpeg and FFprobe are required')
class RealPacingRender(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory(prefix='v23-pacing-')
        cls.addClassCleanup(cls.temporary.cleanup)
        cls.root = Path(cls.temporary.name)
        cls.scenes = ['First complete sentence.', 'Second complete sentence.', 'Final complete sentence.']
        cls.samples = [20640, 32160, 14880]
        base = {'scenes': cls.scenes, 'style': 'minimal', 'language': 'en', 'caption_mode': 'karaoke',
                'target_seconds': 5, 'music': True, 'sfx': True, 'music_volume': .3,
                'storyboard': [{'duration': 1.5}, {'duration': 0}, {'duration': 0}]}

        def voice(text, path, project, probe):
            samples = cls.samples[cls.scenes.index(text)]
            pcm_fixture(path, samples)
            length = samples / timing.SAMPLE_RATE
            words = text.split()
            size = sum(len(word) for word in words)
            cursor = 0
            cues = []
            for word in words:
                end = cursor + length * len(word) / size
                cues.append((cursor, end, word))
                cursor = end
            return length, cues

        cls.projects = {}
        for mode in ('exact', 'natural'):
            directory = cls.root / mode
            directory.mkdir()
            project = copy.deepcopy(base)
            project['pacing_mode'] = mode
            with mock.patch.object(engine, 'synthesize', side_effect=voice):
                engine.render_video(project, directory, STYLES, lambda done, total: None)
            export_scene_manifest(project, directory / 'scene-manifest.json')
            cls.projects[mode] = project
        cls.completed = []
        cls.receipt = {'validated_at': datetime.now(timezone.utc).isoformat(),
                       'scope': 'Real local FFmpeg exact/natural comparison with identical generated PCM narration and a manual scene minimum',
                       'ffmpeg_version': subprocess.check_output(['ffmpeg', '-version'], text=True).splitlines()[0],
                       'external_provider_calls': 0, 'projects': cls.projects}

    @classmethod
    def tearDownClass(cls):
        cls.receipt['completed_checks'] = cls.completed
        cls.receipt['successful'] = len(cls.completed) == 4
        destination = os.getenv('PACING_RENDER_REPORT')
        if destination:
            path = Path(destination)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(cls.receipt, indent=2, sort_keys=True) + '\n')

    def test_same_script_has_exact_and_natural_outputs_with_measured_hold_reduction(self):
        exact, natural = self.projects['exact'], self.projects['natural']
        self.assertEqual((exact['actual_frames'], exact['duration'], exact['container_duration']), (150, 5, 5))
        self.assertEqual((natural['actual_frames'], natural['duration'], natural['container_duration']), (108, 3.6, 3.6))
        self.assertEqual(exact['narration_seconds'], natural['narration_seconds'])
        self.assertEqual(natural['actual_durations'][0], 1.5)
        self.assertEqual(natural['unused_target_seconds'], 1.4)
        self.assertAlmostEqual(exact['added_hold_seconds'] - natural['added_hold_seconds'], 1.4)
        self.completed.append('real_exact_150_frames_vs_natural_108_frames_with_same_narration')

    def test_natural_keeps_all_speech_pcm_and_complete_caption_words(self):
        expected_words = ' '.join(self.scenes).split()
        for mode, project in self.projects.items():
            directory = self.root / mode
            with wave.open(str(directory / 'narration.wav'), 'rb') as full:
                self.assertEqual(full.getnframes(), project['actual_frames'] * 1600)
                for index, scene in enumerate(project['scene_timing']):
                    with wave.open(str(directory / f'{index}.pcm.wav'), 'rb') as original:
                        count = original.getnframes()
                        self.assertEqual(full.readframes(count), original.readframes(count))
                    self.assertFalse(any(full.readframes(scene['frames'] * 1600 - count)))
            cues = [block.splitlines() for block in (directory / 'captions.srt').read_text().strip().split('\n\n')]
            self.assertEqual(' '.join(' '.join(block[2:]) for block in cues).split(), expected_words)
        for index in range(len(self.scenes)):
            self.assertEqual((self.root / 'exact' / f'{index}.pcm.wav').read_bytes(),
                             (self.root / 'natural' / f'{index}.pcm.wav').read_bytes())
        self.completed.append('identical_complete_pcm_samples_and_caption_words_in_both_modes')

    def test_manifest_uses_actual_end_frames_and_includes_measured_pacing(self):
        for mode, project in self.projects.items():
            manifest = json.loads((self.root / mode / 'scene-manifest.json').read_text())
            self.assertEqual(manifest['schema'], 'ai-reels-studio.scene-manifest.v2.7')
            self.assertEqual(manifest['pacing_mode'], mode)
            self.assertEqual(manifest['target_seconds'], 5)
            self.assertEqual(manifest['actual_frames'], project['actual_frames'])
            self.assertEqual(manifest['scenes'][-1]['end_frame'], project['actual_frames'])
            self.assertEqual(manifest['added_hold_seconds'], project['added_hold_seconds'])
            self.assertEqual(manifest['unused_target_seconds'], project['unused_target_seconds'])
            for scene, measured in zip(manifest['scenes'], project['scene_timing']):
                self.assertEqual(scene['narration_seconds'], measured['narration_seconds'])
                self.assertEqual(scene['added_hold_seconds'], measured['added_hold_seconds'])
        self.completed.append('manifest_keeps_requested_ceiling_and_actual_frame_boundaries_separate')

    def test_natural_one_second_floor_is_real_media_without_filling_large_ceiling(self):
        directory = self.root / 'natural-floor'
        directory.mkdir()

        def voice(text, path, project, probe):
            pcm_fixture(path, 4800)
            return .1, [(0, .1, text)]

        project = {'scenes': ['Hi'], 'style': 'minimal', 'storyboard': [], 'caption_mode': 'plain',
                   'target_seconds': 240, 'pacing_mode': 'natural', 'music': False, 'sfx': False}
        with mock.patch.object(engine, 'synthesize', side_effect=voice):
            engine.render_video(project, directory, STYLES, lambda done, total: None)
        self.assertEqual((project['actual_frames'], project['duration'], project['container_duration']), (30, 1, 1))
        self.assertEqual(project['unused_target_seconds'], 239)
        self.assertEqual(project['added_hold_seconds'], .9)
        self.receipt['natural_floor'] = project
        self.completed.append('real_natural_one_second_floor_under_240_second_selected_ceiling')


if __name__ == '__main__':
    unittest.main()
