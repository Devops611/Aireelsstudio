"""Semantic selection, safe-zone layout and actual local media checks."""
from __future__ import annotations

import copy
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import director
import visual_composer as composer


class VisualSelectionTests(unittest.TestCase):
    def test_supported_narrated_subjects_have_distinct_bounded_choices(self):
        examples = {
            'idea': 'Begin with one clear idea.',
            'workflow': 'Connect these steps into a workflow.',
            'model': 'Run your own language model.',
            'voice': 'Keep the complete narration in your video.',
            'video': 'Arrange these clips in a video.',
            'publishing': 'Schedule this video on your calendar.',
            'analytics': 'Review the engagement metrics.',
            'education': 'Open the book and learn one lesson.',
            'nature': 'A leaf collects light for the plant.',
        }
        for expected, narration in examples.items():
            with self.subTest(expected=expected):
                result = composer.resolve_visual(narration, {})
                self.assertEqual(result['kind'], expected)
                self.assertEqual(result['source'], 'keyword')
                self.assertTrue(result['matched_terms'])
                self.assertTrue(result['needs_review'])

    def test_specific_model_and_voice_outrank_generic_video_mentions(self):
        result = composer.resolve_visual(
            'Choose your own model and keep the complete narration for this video.', {})
        self.assertEqual(result['kind'], 'model')
        self.assertIn('model', result['matched_terms'])
        self.assertEqual(composer.resolve_visual('Record narration for a video.', {})['kind'], 'voice')
        self.assertEqual(composer.resolve_visual(
            'Connection ready. Turn one clear idea into a video.', {})['kind'], 'workflow')

    def test_english_boundaries_prevent_substring_and_repetition_errors(self):
        for text in ('The remodelled sculpture stands outside.',
                     'The actor remained speechless in a modelled costume.',
                     'The bookkeeper was leafing through bills.'):
            with self.subTest(text=text):
                result = composer.resolve_visual(text, {})
                self.assertEqual(result['kind'], 'typography')
                self.assertEqual(result['source'], 'fallback')
        first = composer.resolve_visual('An idea and a video.', {})
        repeated = composer.resolve_visual('An idea and a video video video video video.', {})
        self.assertEqual(first['kind'], repeated['kind'])
        self.assertEqual(first['matched_terms'], repeated['matched_terms'])

    def test_bengali_subjects_and_word_boundaries(self):
        for expected, text in (
            ('model', 'নিজের মডেলটি বেছে নিন।'),
            ('voice', 'পরিষ্কার কণ্ঠস্বর ব্যবহার করুন।'),
            ('education', 'বইটি থেকে নতুন কিছু শিখুন।'),
            ('nature', 'গাছের পাতার যত্ন নিন।'),
            ('publishing', 'ভিডিও প্রকাশ করার সময়সূচি ঠিক করুন।'),
        ):
            with self.subTest(expected=expected):
                result = composer.resolve_visual(text, {}, 'bn')
                self.assertEqual(result['kind'], expected)
                self.assertTrue(result['needs_review'])
        self.assertEqual(composer.resolve_visual('জীবন চলতে থাকে।', {}, 'bn')['kind'], 'typography')

    def test_explicit_choice_and_headline_win_without_mutation(self):
        scene = {'visual_kind': 'nature', 'headline': 'A leaf in the light',
                 'visual': 'cube3d', 'duration': 0}
        snapshot = copy.deepcopy(scene)
        result = composer.resolve_visual('Choose a model for this video.', scene)
        self.assertEqual(result, {'kind': 'nature', 'headline': 'A leaf in the light',
                                 'source': 'storyboard', 'matched_terms': [], 'needs_review': False})
        self.assertEqual(scene, snapshot)

    def test_legacy_3d_precedence_matches_saved_project_behavior(self):
        for kind in ('cube3d', 'torus3d'):
            for metadata in ({'visual': kind}, {'visual': kind, 'visual_kind': 'auto'}):
                with self.subTest(metadata=metadata):
                    result = composer.resolve_visual('Run a language model.', metadata)
                    self.assertEqual(result['kind'], kind)
                    self.assertEqual(result['source'], 'legacy3d')
                    self.assertTrue(result['needs_review'])
            self.assertEqual(composer.resolve_visual('Run a language model.',
                {'visual': kind, 'visual_kind': 'typography'})['kind'], 'typography')

    def test_unknown_subject_is_neutral_and_flagged(self):
        result = composer.resolve_visual('A violinist crosses an ancient courtyard.', {})
        self.assertEqual(result['kind'], 'typography')
        self.assertEqual(result['source'], 'fallback')
        self.assertEqual(result['matched_terms'], [])
        self.assertTrue(result['needs_review'])

    def test_headline_is_a_bounded_excerpt_and_keeps_initial_negation(self):
        text = 'Do not remove any spoken words when turning this longer original explanation into a short headline for the viewer.'
        result = composer.resolve_visual(text, {})
        self.assertTrue(result['headline'].startswith('Do not remove'))
        self.assertLessEqual(len(result['headline']), 72)
        self.assertTrue(result['headline'].endswith('…'))
        self.assertEqual(text, 'Do not remove any spoken words when turning this longer original explanation into a short headline for the viewer.')
        self.assertEqual(composer.resolve_visual('Go.', {})['headline'], 'Go')
        self.assertTrue(composer.resolve_visual('!!!', {})['headline'])

    def test_malformed_visual_metadata_is_rejected(self):
        for scene in ({'visual_kind': 'photoreal'}, {'visual_kind': None},
                      {'visual_kind': []}, {'headline': 'x'*73},
                      {'headline': None}, {'headline': 'line\nline'},
                      {'headline': '\x00'}):
            with self.subTest(scene=scene), self.assertRaises(ValueError):
                composer.resolve_visual('One idea.', scene)

    def test_api_side_resolver_needs_no_render_packages(self):
        command = ('import sys; import visual_composer as v; '
                   'assert "cv2" not in sys.modules; '
                   'assert "numpy" not in sys.modules; '
                   'assert v.resolve_visual("One idea.", {})["kind"] == "idea"')
        subprocess.run([sys.executable, '-c', command], cwd=Path(__file__).parent,
                       check=True, capture_output=True, timeout=10)


class DirectorVisualTests(unittest.TestCase):
    @staticmethod
    def planned(scene, calls=None):
        def generate(messages, **kwargs):
            if calls is not None:
                calls.append((messages, kwargs))
            return json.dumps({'scenes': [scene]}, ensure_ascii=False)
        return director.plan({'topic': 'A useful idea', 'provider': 'connection',
                              'duration': 17}, generate=generate)

    def test_old_model_scene_remains_compatible_without_invented_fields(self):
        scene = {'narration': 'Keep one useful idea.', 'transition': 'fade', 'visual': 'orbit'}
        result = self.planned(scene)['scenes'][0]
        self.assertEqual(result, dict(scene, duration=0))

    def test_model_visual_plan_survives_director_projection(self):
        scene = {'narration': 'Keep one useful idea.', 'transition': 'fade', 'visual': 'orbit',
                 'visual_kind': 'idea', 'headline': 'One useful idea'}
        calls = []
        result = self.planned(scene, calls)['scenes'][0]
        self.assertEqual(result, dict(scene, duration=0))
        prompt = calls[0][0][0]['content']
        self.assertIn('visual_kind', prompt)
        self.assertIn('not generated photos', prompt)
        self.assertEqual(len(calls), 1)

    def test_invalid_model_visual_plan_fails_without_an_inference_retry(self):
        base = {'narration': 'Keep one useful idea.', 'transition': 'fade', 'visual': 'orbit'}
        for invalid in ({'visual_kind': 'images'}, {'visual_kind': None},
                        {'headline': ['title']}, {'headline': 'x'*73}):
            calls = []
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                self.planned(dict(base, **invalid), calls)
            self.assertEqual(len(calls), 1)


class IllustrationRasterTests(unittest.TestCase):
    def test_every_subject_stays_inside_reserved_art_zone(self):
        import numpy as np
        signatures = set()
        for bg, fg in (('101124', 'A78BFA'), ('F4F4F4', '243447')):
            for kind in composer.VISUAL_KINDS[1:]:
                with self.subTest(kind=kind, background=bg):
                    frame = composer.render_scene_frame(kind, bg, fg)
                    # The leftmost pixel provides the same per-row background
                    # outside the art. This catches accidental header/caption
                    # overlap without reproducing the compositor's shapes.
                    difference = np.max(np.abs(frame.astype(int)-frame[:, :1, :].astype(int)), axis=2)
                    ys, xs = np.nonzero(difference > 12)
                    self.assertGreater(len(xs), 4000)
                    self.assertGreaterEqual(int(xs.min()), composer.ART_BOX[0])
                    self.assertGreaterEqual(int(ys.min()), composer.ART_BOX[1])
                    self.assertLessEqual(int(xs.max()), composer.ART_BOX[2])
                    self.assertLessEqual(int(ys.max()), composer.ART_BOX[3])
                    signatures.add(hash(frame[600:1200].tobytes()))
        self.assertEqual(len(signatures), 20)

    def test_main_subject_is_visible_on_first_and_last_frame(self):
        import numpy as np
        for kind in composer.VISUAL_KINDS[1:]:
            for transition in ('fade', 'slide', 'zoom'):
                with self.subTest(kind=kind, transition=transition):
                    first = composer.render_scene_frame(kind, '101124', 'A78BFA',
                        frame_index=0, frame_count=30, amplitude=0, transition=transition)
                    last = composer.render_scene_frame(kind, '101124', 'A78BFA',
                        frame_index=29, frame_count=30, amplitude=0, transition=transition)
                    self.assertTrue(np.array_equal(first[600:1200], last[600:1200]))
                    self.assertGreater(float(first[600:1200].std()), 10)

    def test_measured_silence_keeps_waveform_flat_and_speech_changes_only_wave_region(self):
        import numpy as np
        silent = composer.render_scene_frame('voice', '101124', 'A78BFA', amplitude=0)
        spoken = composer.render_scene_frame('voice', '101124', 'A78BFA', amplitude=1)
        delta = np.max(np.abs(spoken.astype(int)-silent.astype(int)), axis=2)
        ys, xs = np.nonzero(delta > 20)
        self.assertGreater(len(xs), 10000)
        self.assertTrue(490 <= xs.min() <= xs.max() <= 900)
        self.assertTrue(810 <= ys.min() <= ys.max() <= 1036)
        self.assertTrue(np.array_equal(silent[:, :450], spoken[:, :450]))

    def test_near_identical_palette_still_has_a_visible_subject(self):
        frame = composer.render_scene_frame('model', 'eeeeee', 'eeeeee')
        self.assertGreater(float(frame[700:1150, 300:780].std()), 25)

    def test_invalid_media_contract_fails_before_starting_ffmpeg(self):
        base = dict(path='unused.mp4', kind='voice', frame_count=30, bg='101124', fg='A78BFA')
        invalid = ({'kind': 'auto'}, {'frame_count': 0}, {'frame_count': 7201},
                   {'frame_count': True}, {'bg': '#ffffff'}, {'transition': 'spin'},
                   {'amplitudes': [0]*29}, {'amplitudes': [float('nan')]*30},
                   {'amplitudes': [-.1]*30}, {'amplitudes': [1.1]*30})
        with patch('visual_composer.subprocess.Popen', side_effect=AssertionError('No encoder may start')):
            for change in invalid:
                with self.subTest(change=change), self.assertRaises(ValueError):
                    composer.render_scene_base(**dict(base, **change))


class IllustrationMediaTests(unittest.TestCase):
    def test_real_mp4_has_exact_frames_full_resolution_no_audio_and_two_second_gop(self):
        import cv2
        with tempfile.TemporaryDirectory(prefix='visual-media-') as temporary:
            path = Path(temporary)/'voice.mp4'
            composer.render_scene_base(path, 'voice', 91, '101124', 'A78BFA',
                                       amplitudes=[0]*30+[.8]*61, transition='slide')
            inspected = subprocess.run(['ffprobe', '-v', 'error', '-count_frames',
                '-show_streams', '-show_format', '-show_frames', '-of', 'json', str(path)],
                check=True, capture_output=True, timeout=20)
            details = json.loads(inspected.stdout)
            self.assertEqual(len(details['streams']), 1)
            video = details['streams'][0]
            self.assertEqual(video['codec_name'], 'h264')
            self.assertEqual(video['pix_fmt'], 'yuv420p')
            self.assertEqual((video['width'], video['height']), (1080, 1920))
            self.assertEqual(video['r_frame_rate'], '30/1')
            self.assertEqual(int(video['nb_read_frames']), 91)
            self.assertAlmostEqual(float(video['duration']), 91/30, places=5)
            keys = [index for index, frame in enumerate(details['frames']) if frame['key_frame']]
            self.assertEqual(keys, [0, 60])
            capture = cv2.VideoCapture(str(path))
            try:
                ok, first = capture.read()
                self.assertTrue(ok)
                capture.set(cv2.CAP_PROP_POS_FRAMES, 90)
                ok, last = capture.read()
                self.assertTrue(ok)
                self.assertGreater(float(first[700:1150].std()), 10)
                self.assertGreater(float(last[700:1150].std()), 10)
            finally:
                capture.release()


class RenderVideoExportSettingsTests(unittest.TestCase):
    @staticmethod
    def _has_flag(args, flag, value):
        return any(args[idx] == flag and idx + 1 < len(args) and args[idx + 1] == value
                   for idx in range(len(args)))

    def test_render_video_passes_crf18_yuv420p_faststart_192k_and_bounded_threads(self):
        import engine
        import voice

        for aspect in ('9:16', '16:9'):
            with self.subTest(aspect=aspect), tempfile.TemporaryDirectory() as directory:
                recorded = []
                payload = {
                    'style': 'editorial',
                    'scenes': ['One clear idea.'],
                    'aspect_ratio': aspect,
                    'language': 'en',
                    'caption_mode': 'plain',
                }
                styles = {'editorial': ('101124', 'A78BFA')}
                words = voice.estimated_word_timings('One clear idea.', 1.0)
                with patch.object(engine, 'synthesize', return_value=(1.0, words)), \
                        patch.object(engine, 'pcm_samples', return_value=48000), \
                        patch.object(engine, 'assemble_narration'), \
                        patch.object(engine, 'narration_envelope', return_value=[0.5] * 45), \
                        patch.object(engine, 'render_scene_base'), \
                        patch.object(engine, 'soundtrack'), \
                        patch.object(engine, 'verify_output', return_value={'duration': 1.5}), \
                        patch.object(engine, 'run', side_effect=lambda args, cwd: recorded.append(list(args))):
                    engine.render_video(payload, directory, styles, lambda *_: None)

                scene_cmd = next(cmd for cmd in recorded if cmd[-1] == '0.mp4')
                self.assertTrue(self._has_flag(scene_cmd, '-crf', '18'))
                self.assertTrue(self._has_flag(scene_cmd, '-pix_fmt', 'yuv420p'))
                self.assertTrue(self._has_flag(scene_cmd, '-threads', '2'))

                mux_cmd = next(cmd for cmd in recorded if cmd[-1] == 'video.mp4')
                self.assertTrue(self._has_flag(mux_cmd, '-movflags', '+faststart'))
                self.assertTrue(self._has_flag(mux_cmd, '-b:a', '192k'))
                if aspect == '9:16':
                    self.assertTrue(self._has_flag(mux_cmd, '-c:v', 'copy'))
                else:
                    self.assertTrue(self._has_flag(mux_cmd, '-crf', '18'))
                    self.assertTrue(self._has_flag(mux_cmd, '-pix_fmt', 'yuv420p'))
                    self.assertTrue(self._has_flag(mux_cmd, '-threads', '2'))


if __name__ == '__main__':
    unittest.main()
