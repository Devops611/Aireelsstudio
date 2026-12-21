"""Measured timing regression: local FFmpeg fixtures and isolated SQLite only."""
from __future__ import annotations

from datetime import datetime, timezone
import copy
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest
import uuid
import wave
from unittest import mock

import numpy as np

import billing
import database
import duration_render as timing
import engine
import render_queue as queue
import render_worker


def write_voice(path, seconds, rate=48000, channels=1, frequency=330):
    samples = round(seconds * rate)
    signal = (np.sin(np.arange(samples) * (2 * np.pi * frequency / rate)) * 7000).astype('<i2')
    if channels == 2:
        signal = np.repeat(signal[:, None], 2, axis=1).reshape(-1)
    with wave.open(str(path), 'wb') as output:
        output.setparams((channels, 2, rate, 0, 'NONE', 'not compressed'))
        output.writeframes(signal.tobytes())
    return samples


class DurationAllocation(unittest.TestCase):
    def test_arbitrary_target_uses_exact_frames_and_keeps_every_scene_minimum(self):
        lengths = [24960, 59040, 17280]
        plan = timing.allocate_frames(lengths, [0.8, 0, 1.2], 7)
        self.assertEqual(plan.total_frames, 210)
        self.assertEqual(plan.total_samples, 7 * 48000)
        self.assertGreaterEqual(plan.scene_frames[0], 24)
        self.assertGreaterEqual(plan.scene_frames[2], 36)
        for frames, samples in zip(plan.scene_frames, lengths):
            self.assertGreaterEqual(frames * 1600, samples + 4800)
        self.assertEqual(plan.receipt()['duration'], 7)
        self.assertEqual(plan.receipt()['timing_mode'], 'target')

    def test_one_second_accepts_short_complete_speech_and_refuses_overrun(self):
        plan = timing.allocate_frames([33600], [0], 1)
        self.assertEqual(plan.scene_frames, (30,))
        with self.assertRaisesRegex(timing.DurationFitError, 'at least 2 seconds'):
            timing.allocate_frames([45600], [0], 1)

    def test_maximum_target_is_7200_frames_and_auto_is_hard_capped(self):
        plan = timing.allocate_frames([48000, 96000], [80, 60], 240)
        self.assertEqual(plan.total_frames, 7200)
        self.assertEqual(plan.total_samples, 11520000)
        with self.assertRaisesRegex(timing.DurationFitError, '4-minute'):
            timing.allocate_frames([round(239.5 * 48000)], [0])

    def test_automatic_mode_retains_legacy_tail_without_filling_four_minutes(self):
        plan = timing.allocate_frames([48000], [0])
        self.assertIsNone(plan.target_seconds)
        self.assertGreaterEqual(plan.receipt()['duration'], 1.55)
        self.assertLess(plan.receipt()['duration'], 1.55 + 1 / 30)
        self.assertEqual(plan.receipt()['timing_mode'], 'auto')

    def test_scene_minimums_cannot_force_a_target_overrun(self):
        with self.assertRaisesRegex(timing.DurationFitError, 'scene minimums need at least 6'):
            timing.allocate_frames([4800, 4800], [3, 3], 5)
        for value in [float('nan'), float('inf'), -1, 241, True]:
            with self.subTest(value=value), self.assertRaises(ValueError):
                timing.allocate_frames([4800], [value], 5)

    def test_pcm_assembly_keeps_all_samples_and_silent_padding(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            paths = [root / 'first.wav', root / 'second.wav']
            counts = [write_voice(paths[0], 0.4, channels=2),
                      write_voice(paths[1], 0.7, channels=2)]
            plan = timing.allocate_frames(counts, [0, 0], 3)
            output = root / 'joined.wav'
            timing.assemble_narration(output, paths, plan)
            with wave.open(str(output), 'rb') as joined:
                self.assertEqual(joined.getnframes(), 144000)
                for path, samples, frames in zip(paths, counts, plan.scene_frames):
                    with wave.open(str(path), 'rb') as original:
                        self.assertEqual(joined.readframes(samples), original.readframes(samples))
                    silence = joined.readframes(frames * 1600 - samples)
                    self.assertFalse(any(silence))
                self.assertEqual(joined.readframes(1), b'')

    def test_changed_audio_is_rejected_instead_of_trimmed_to_slot(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / 'speech.wav'
            count = write_voice(source, .4, channels=2)
            plan = timing.allocate_frames([count], [0], 1)
            write_voice(source, 1.2, channels=2)
            with self.assertRaisesRegex(ValueError, 'changed after timing'):
                timing.assemble_narration(root / 'joined.wav', [source], plan)

    def test_safe_error_receipt_does_not_accept_arbitrary_child_log_text(self):
        error = timing.DurationFitError(75, 1)
        self.assertEqual(timing.failure_message(error.receipt()), str(error))
        self.assertIsNone(timing.failure_message({'code': 'provider_error', 'message': 'secret-provider-token'}))
        self.assertIsNone(timing.failure_message({'code': 'duration_does_not_fit', 'required_frames': 'secret'}))

    def test_output_verifier_checks_real_frame_count_and_hard_container_limit(self):
        valid = {'streams': [
            {'codec_type': 'video', 'nb_read_frames': '7200', 'r_frame_rate': '30/1',
             'avg_frame_rate': '30/1', 'duration_ts': 7200000, 'time_base': '1/30000', 'start_time': '0'},
            {'codec_type': 'audio', 'duration_ts': 11520000, 'time_base': '1/48000'}],
            'format': {'duration': '240.000000'}}
        with mock.patch.object(timing.subprocess, 'check_output', return_value=json.dumps(valid).encode()):
            self.assertEqual(timing.verify_output('fixture.mp4', 7200, 240)['duration'], 240)
        for mutation in ('frame_count', 'container', 'video_length', 'audio_length'):
            invalid = copy.deepcopy(valid)
            if mutation == 'frame_count':
                invalid['streams'][0]['nb_read_frames'] = '7199'
            elif mutation == 'container':
                invalid['format']['duration'] = '240.000001'
            elif mutation == 'video_length':
                invalid['streams'][0]['duration_ts'] += 1000
            else:
                invalid['streams'][1]['duration_ts'] += 1024
            with self.subTest(mutation=mutation), \
                 mock.patch.object(timing.subprocess, 'check_output', return_value=json.dumps(invalid).encode()), \
                 self.assertRaises(timing.OutputTimingError):
                timing.verify_output('fixture.mp4', 7200, 240)


class WorkerTiming(unittest.TestCase):
    def test_child_writes_fit_receipt_before_rejecting_and_never_exports_success(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            spec = root / 'spec.json'
            spec.write_text(json.dumps({'scenes': ['Too much narration'], 'target_seconds': 1}))
            old_cwd = Path.cwd()
            try:
                with mock.patch.object(engine, 'render_video', side_effect=timing.DurationFitError(90, 1)), \
                     mock.patch('hyperframes_adapter.export_scene_manifest') as export, \
                     self.assertRaises(timing.DurationFitError):
                    render_worker.render_child(spec, root)
                export.assert_not_called()
            finally:
                os.chdir(old_cwd)
            self.assertFalse((root / 'result.json').exists())
            self.assertIn('at least 3 seconds', render_worker._render_failure(root))

    def test_parent_receipt_guard_rejects_wrong_target_or_over_four_minutes(self):
        plan = timing.allocate_frames([48000], [0], 2)
        result = {**plan.receipt(), 'container_duration': 2}
        render_worker._check_result_timing(result, 2)
        for updates in ({'actual_frames': 7201}, {'container_duration': 240.001},
                        {'target_seconds': 1}, {'actual_durations': [float('nan')]}):
            with self.subTest(updates=updates), self.assertRaises(timing.OutputTimingError):
                render_worker._check_result_timing({**result, **updates}, 2)

    def test_failed_fit_releases_real_reservation_and_keeps_actionable_error(self):
        with tempfile.TemporaryDirectory() as directory, \
             mock.patch.dict(os.environ, {'BILLING_MODE': 'sandbox', 'DATABASE_URL': '',
                                          'RENDER_LEASE_SECONDS': '60'}):
            root = Path(directory)
            db = lambda: database.connect(root / 'db.sqlite')
            database.configure(db)
            billing.init(db)
            queue.init(db)
            uid, pid = uuid.uuid4().hex, uuid.uuid4().hex
            billing.ensure_account(db, uid)
            spec = {'id': pid, 'title': 'Short target', 'scenes': ['Complete narration'],
                    'storyboard': [], 'style': 'cinematic', 'target_seconds': 1}
            with db() as connection:
                connection.execute('BEGIN IMMEDIATE')
                queue.enqueue(connection, uid, spec)
            job = queue.claim(db, 'timing-fixture-worker')
            self.assertEqual(billing.account(db, uid)['reserved'], 1)

            def failed_child(args, **kwargs):
                attempt = Path(args[-1])
                (attempt / 'error.json').write_text(json.dumps(timing.DurationFitError(90, 1).receipt()))
                process = mock.Mock()
                process.returncode = 1
                process.poll.return_value = 1
                return process

            with mock.patch.object(render_worker.subprocess, 'Popen', side_effect=failed_child):
                self.assertTrue(render_worker.run_job(db, root, job))
            failed = queue.get_job(db, uid, pid)
            self.assertEqual(failed['status'], 'failed')
            self.assertIn('Choose at least 3 seconds', failed['error'])
            self.assertIn('Reserved credits released', failed['error'])
            account = billing.account(db, uid)
            self.assertEqual((account['used'], account['reserved'], account['available']), (0, 0, 30))
            self.assertFalse((root / uid / 'projects' / pid / 'video.mp4').exists())


@unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'Local FFmpeg and FFprobe are required')
class RealDurationRender(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory(prefix='v22-render-timing-')
        cls.addClassCleanup(cls.temporary.cleanup)
        cls.root = Path(cls.temporary.name)
        cls.scenes = ['First scene', 'Second scene', 'Final scene']
        cls.lengths = [0.43, 0.67, 0.31]
        cls.events, cls.commands = [], []
        cls.project = {'scenes': cls.scenes, 'style': 'minimal', 'language': 'en',
                       'caption_mode': 'karaoke', 'target_seconds': 5, 'voice_volume': 1,
                       'music_volume': .3, 'music': True, 'sfx': True,
                       'storyboard': [{'duration': 0, 'transition': transition, 'visual': visual}
                                      for transition, visual in [('fade', 'orbit'), ('slide', 'pulse'), ('zoom', 'grid')]]}
        real_run = engine.run

        def voice(text, path, project, probe):
            index = cls.scenes.index(text)
            cls.events.append(('speech', index))
            samples = write_voice(path, cls.lengths[index], rate=44100, frequency=330 + 110 * index)
            length = samples / 44100
            return length, [(0, length, text)]

        def execute(args, cwd):
            cls.commands.append(args)
            if '-c:v' in args:
                cls.events.append(('video', str(args[-1])))
            return real_run(args, cwd)

        with mock.patch.object(engine, 'synthesize', side_effect=voice), \
             mock.patch.object(engine, 'run', side_effect=execute):
            try:
                engine.render_video(cls.project, cls.root, render_worker.STYLES, lambda done, total: None)
            except Exception:
                # A local timing failure should print measured media, never provider secrets.
                if (cls.root / 'video.mp4').exists():
                    print(subprocess.check_output(['ffprobe', '-v', 'error', '-show_streams', '-show_format',
                                                   '-of', 'json', str(cls.root / 'video.mp4')], text=True))
                raise
        cls.completed = []
        cls.receipt = {'validated_at': datetime.now(timezone.utc).isoformat(),
                       'scope': 'Real 1080x1920 five-second multiscene render using generated local PCM voices; no network',
                       'ffmpeg_version': subprocess.check_output(['ffmpeg', '-version'], text=True).splitlines()[0],
                       'live_provider_calls': 0, 'result': cls.project}
        cls.media = json.loads(subprocess.check_output(['ffprobe', '-v', 'error', '-show_streams',
            '-show_format', '-of', 'json', str(cls.root / 'video.mp4')], text=True))

    @classmethod
    def tearDownClass(cls):
        cls.receipt['completed_checks'] = cls.completed
        cls.receipt['successful'] = len(cls.completed) == 8
        report = os.getenv('DURATION_RENDER_REPORT')
        if report:
            path = Path(report)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(cls.receipt, indent=2, sort_keys=True) + '\n')

    def test_real_multiscene_render_has_exact_target_frames_and_audio_duration(self):
        self.assertEqual(self.project['actual_frames'], 150)
        self.assertEqual(self.project['duration'], 5)
        self.assertEqual(self.project['container_duration'], 5)
        video = next(stream for stream in self.media['streams'] if stream['codec_type'] == 'video')
        audio = next(stream for stream in self.media['streams'] if stream['codec_type'] == 'audio')
        self.assertEqual((video['width'], video['height'], video['nb_frames']), (1080, 1920, '150'))
        self.assertEqual((audio['sample_rate'], audio['channels'], audio['profile']), ('48000', 2, 'LC'))
        self.assertEqual(float(audio['duration']), 5)
        self.assertTrue(any(seconds * 30 % 30 != 0 for seconds in self.project['actual_durations']))
        self.completed.append('real_1080p_multiscene_exact_150_frames_5_seconds')

    def test_all_voice_is_measured_before_visuals_and_pcm_preserves_each_scene(self):
        first_visual = next(index for index, event in enumerate(self.events) if event[0] == 'video')
        self.assertEqual([event[0] for event in self.events[:first_visual]], ['speech'] * 3)
        with wave.open(str(self.root / 'narration.wav'), 'rb') as full:
            self.assertEqual(full.getnframes(), 240000)
            for index, seconds in enumerate(self.project['actual_durations']):
                with wave.open(str(self.root / f'{index}.pcm.wav'), 'rb') as original:
                    count = original.getnframes()
                    self.assertEqual(full.readframes(count), original.readframes(count))
                self.assertFalse(any(full.readframes(round(seconds * 48000) - count)))
        for args in self.commands:
            self.assertNotIn('-shortest', args)
            self.assertNotIn('-t', args)
        self.completed.append('all_narration_measured_first_and_every_pcm_sample_retained')

    def test_keyframes_stay_within_two_seconds_in_raw_render(self):
        info = json.loads(subprocess.check_output(['ffprobe', '-v', 'error', '-select_streams', 'v:0',
            '-skip_frame', 'nokey', '-show_frames', '-show_entries',
            'frame=best_effort_timestamp_time,key_frame', '-of', 'json', str(self.root / 'video.mp4')]))
        keys = [float(frame['best_effort_timestamp_time']) for frame in info['frames'] if frame.get('key_frame') == 1]
        self.assertEqual(keys[0], 0)
        self.assertTrue(all(right - left <= 2.000001 for left, right in zip(keys, keys[1:] + [5])))
        self.receipt['raw_keyframe_seconds'] = keys
        self.completed.append('raw_video_closed_gop_at_most_two_seconds')

    def test_captions_use_allocated_offsets_and_real_verifier_rejects_wrong_frame_count(self):
        captions = (self.root / 'captions.srt').read_text()
        offset = 0
        for text, length, scene_duration in zip(self.scenes, self.lengths, self.project['actual_durations']):
            self.assertIn(f'{engine.stamp(offset)} --> {engine.stamp(offset + length)}\n{text}', captions)
            offset += scene_duration
        with self.assertRaises(timing.OutputTimingError):
            timing.verify_output(self.root / 'video.mp4', 149)
        self.completed.append('captions_follow_frame_allocations_and_decoded_frame_count_is_authoritative')

    def test_overlong_narration_fails_before_any_visual_encoding(self):
        directory = self.root / 'cannot-fit'
        directory.mkdir()
        made = []

        def voice(text, path, project, probe):
            made.append(text)
            write_voice(path, .65)
            return .65, [(0, .65, text)]

        project = {'scenes': ['First', 'Second'], 'storyboard': [], 'style': 'minimal', 'target_seconds': 1}
        with mock.patch.object(engine, 'synthesize', side_effect=voice), \
             mock.patch.object(engine, 'run', wraps=engine.run) as run, \
             self.assertRaisesRegex(timing.DurationFitError, 'Choose at least 2 seconds'):
            engine.render_video(project, directory, render_worker.STYLES, lambda done, total: None)
        self.assertEqual(made, ['First', 'Second'])
        self.assertFalse(any('-c:v' in call.args[0] for call in run.call_args_list))
        self.assertEqual(list(directory.glob('*.mp4')), [])
        self.completed.append('measured_overrun_rejected_before_visual_render')

    def test_one_second_target_renders_complete_short_word_without_audio_drift(self):
        directory = self.root / 'one-second'
        directory.mkdir()

        def voice(text, path, project, probe):
            write_voice(path, .45)
            return .45, [(0, .45, text)]

        project = {'scenes': ['Hi'], 'storyboard': [], 'style': 'minimal', 'target_seconds': 1,
                   'caption_mode': 'plain', 'music': False, 'sfx': False}
        with mock.patch.object(engine, 'synthesize', side_effect=voice):
            engine.render_video(project, directory, render_worker.STYLES, lambda done, total: None)
        self.assertEqual((project['actual_frames'], project['duration'], project['container_duration']), (30, 1, 1))
        self.receipt['one_second_result'] = project
        self.completed.append('real_one_second_30_frame_short_word_render')

    def test_legacy_automatic_fractional_duration_keeps_sample_accurate_aac(self):
        directory = self.root / 'automatic'
        directory.mkdir()

        def voice(text, path, project, probe):
            write_voice(path, 1)
            return 1, [(0, 1, text)]

        project = {'scenes': ['Automatic timing'], 'storyboard': [], 'style': 'minimal',
                   'caption_mode': 'off', 'music': False, 'sfx': False}
        with mock.patch.object(engine, 'synthesize', side_effect=voice):
            engine.render_video(project, directory, render_worker.STYLES, lambda done, total: None)
        self.assertEqual(project['actual_frames'], 47)
        self.assertEqual(project['duration'], 47 / 30)
        self.assertIsNone(project['target_seconds'])
        self.assertEqual(project['timing_mode'], 'auto')
        self.receipt['automatic_result'] = project
        self.completed.append('fractional_auto_duration_preserves_audio_samples_with_high_resolution_movie_timescale')

    def test_actual_offline_single_word_has_success_or_actionable_measured_fit_error(self):
        directory = self.root / 'offline-one-word'
        directory.mkdir()
        project = {'scenes': ['Hi'], 'storyboard': [], 'style': 'minimal', 'target_seconds': 1,
                   'caption_mode': 'off', 'music': False, 'sfx': False, 'voice_provider': 'offline'}
        try:
            engine.render_video(project, directory, render_worker.STYLES, lambda done, total: None)
        except timing.DurationFitError as error:
            self.assertGreater(error.required_seconds, 1)
            self.assertIn('Choose at least', str(error))
            self.assertFalse((directory / 'video.mp4').exists())
            self.receipt['offline_single_word'] = {'fit': False, 'message': str(error)}
        else:
            self.assertEqual((project['actual_frames'], project['duration']), (30, 1))
            self.receipt['offline_single_word'] = {'fit': True, 'result': project}
        self.completed.append('actual_offline_voice_measured_before_one_second_target')


if __name__ == '__main__':
    unittest.main()

