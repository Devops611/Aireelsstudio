"""Narration/illustration receipt boundaries and authored-choice regressions."""
import copy
import tempfile
import unittest
import wave
import shutil
import subprocess
from pathlib import Path
from unittest.mock import patch

import numpy as np

import duration_render
import engine
import projects
import render_queue
import timeline
import visual_sync


def fixture():
    p = {'scenes': ['Keep every word.', 'Choose your own model.'],
         'target_seconds': 4, 'pacing_mode': 'natural'}
    p['storyboard'] = [{'visual_kind': 'typography', 'headline': p['scenes'][0]},
                       {'visual_kind': 'model', 'headline': p['scenes'][1]}]
    plan = duration_render.allocate_frames([48000, 60000], [0, 0], 4, 'natural')
    p.update(plan.receipt())
    p['container_duration'] = p['duration']
    records = []
    cursor = 0
    for index, text in enumerate(p['scenes']):
        info = {'kind': ('typography', 'model')[index], 'headline': text,
                'source': 'storyboard', 'needs_review': False}
        captions = {'effective_mode': 'plain', 'timing_source': 'estimated_duration',
                    'precision': 'estimated', 'segments': [{'start': 0,
                    'end': plan.speech_samples[index] / 48000, 'text': text}]}
        records.append(visual_sync.scene_record(info, captions, cursor,
                       plan.scene_frames[index], plan.speech_samples[index]))
        cursor += plan.scene_frames[index]
    return p, visual_sync.build_report(p, records)


class AuthoredVisuals(unittest.TestCase):
    def test_batch_variants_never_replace_a_director_visual_with_arbitrary_geometry(self):
        import automation
        planned = {'topic': 'A clear idea', 'scenes': [{'narration': 'Choose a model.',
                   'visual': 'orbit', 'transition': 'fade', 'duration': 0}],
                   'target_seconds': 17, 'pacing_mode': 'natural', 'speed': 0, 'language': 'en'}
        with patch.object(automation, 'plan', side_effect=lambda *a, **kw: copy.deepcopy(planned)):
            variants = automation.batch({'count': 5})
        self.assertTrue(all(item['storyboard'] == planned['scenes'] for item in variants))
    def test_prepare_quote_and_queue_keep_subject_and_headline_but_not_review_claim(self):
        body = {'script': 'Choose your own model.', 'target_seconds': 17,
                'pacing_mode': 'natural', 'storyboard': [{'narration': 'Choose your own model.',
                 'visual_kind': 'model', 'headline': 'Your model, your choice',
                 'visual_review': {'kind': 'nature', 'needs_review': False}}]}
        prepared = projects.prepare_script(body)
        self.assertEqual(prepared['scenes'][0]['visual_review']['kind'], 'model')
        with tempfile.TemporaryDirectory() as root:
            p = projects.validate(root, 'a' * 32, body)
        canonical = render_queue._canonical_project(p)
        self.assertEqual(canonical['storyboard'][0]['visual_kind'], 'model')
        self.assertEqual(canonical['storyboard'][0]['headline'], 'Your model, your choice')
        self.assertNotIn('visual_review', canonical['storyboard'][0])
        changed = copy.deepcopy(canonical)
        changed['storyboard'][0]['headline'] = 'Changed subject review'
        self.assertNotEqual(render_queue._request_hash(canonical), render_queue._request_hash(changed))
        self.assertEqual(render_queue.credit_cost(canonical), 1)

    def test_old_metadata_does_not_gain_new_defaults_and_old_3d_cost_survives(self):
        old = timeline.validate([{'visual': 'cube3d'}], 1, 17)
        self.assertEqual(old, [{'duration': 0., 'transition': 'fade', 'visual': 'cube3d'}])
        self.assertEqual(render_queue.credit_cost({'scenes': ['A cube.'], 'storyboard': old,
                                                   'target_seconds': 17}), 2)
        selected = [dict(old[0], visual_kind='model')]
        self.assertEqual(render_queue.credit_cost({'scenes': ['A model.'], 'storyboard': selected,
                                                   'target_seconds': 17}), 1)

    def test_bounded_subject_and_headline_validation(self):
        invalid = [{'visual_kind': 'imaginary-provider'}, {'headline': 'x' * 73},
                   {'headline': 'two\nlines'}, {'headline': 5}, {'headline': '\x00bad'},
                   {'headline': '\ud800'}]
        for scene in invalid:
            with self.subTest(scene=repr(scene)), self.assertRaises(ValueError):
                timeline.validate([scene], 1, 17)
        self.assertEqual(timeline.validate([{'headline': 'বাংলা গল্প', 'visual_kind': 'education'}],
                                           1, 17)[0]['headline'], 'বাংলা গল্প')

    def test_client_cannot_change_request_identity_with_forged_presentation_receipt(self):
        p, report = fixture()
        with_report = {**p, 'visual_sync': report}
        self.assertEqual(render_queue._request_hash(p), render_queue._request_hash(with_report))
        self.assertIn('visual_sync', render_queue.MEASURED_FIELDS)


class PresentationReceipts(unittest.TestCase):
    def test_valid_report_uses_one_clock_and_preserves_every_caption_word(self):
        p, report = fixture()
        self.assertIs(visual_sync.validate_report(report, p), report)
        self.assertEqual(report['scenes'][1]['start_frame'], p['scene_timing'][0]['frames'])
        self.assertEqual(report['scenes'][-1]['end_frame'], p['actual_frames'])
        self.assertEqual(' '.join(s['text'] for row in report['scenes']
                                  for s in row['caption_segments']), ' '.join(p['scenes']))

    def test_bad_wording_times_precision_review_and_scene_offsets_are_rejected(self):
        p, base = fixture()
        cases = [
            lambda r: r['scenes'][0]['caption_segments'][0].update(text='Dropped a word.'),
            lambda r: r['scenes'][0]['caption_segments'][0].update(start=float('nan')),
            lambda r: r['scenes'][0]['caption_segments'][0].update(end=3),
            lambda r: r['scenes'][1].update(start_frame=0),
            lambda r: r['scenes'][0].update(narration_end_frame=0),
            lambda r: r['scenes'][0].update(caption_mode='karaoke'),
            lambda r: r['scenes'][0].update(timing_precision='word', caption_mode='karaoke'),
            lambda r: r['scenes'][0].update(kind='nature'),
            lambda r: r['scenes'][0].update(headline='An unrelated headline'),
            lambda r: r['scenes'][0].update(source='keyword', needs_review=False),
            lambda r: r.update(hold_ratio=1),
        ]
        for mutate in cases:
            report = copy.deepcopy(base)
            mutate(report)
            with self.subTest(report=report), self.assertRaises(ValueError):
                visual_sync.validate_report(report, p)

    def test_estimates_and_large_holds_get_review_notes_not_a_semantic_score(self):
        p, report = fixture()
        self.assertTrue(any('estimated' in text for text in report['warnings']))
        self.assertTrue(any('hold time' in text for text in report['warnings']))
        self.assertNotIn('semantic_score', report)

    def test_queue_binds_presentation_to_saved_script_before_capturing_credits(self):
        from test_pacing_queue import PacingQueueTests
        harness = PacingQueueTests(methodName='runTest')
        harness.setUp()
        self.addCleanup(harness.doCleanups)
        project, report = fixture()
        job, folder = harness.attempt(script='\n'.join(project['scenes']),
            storyboard=project['storyboard'], target_seconds=4, pacing_mode='natural',
            visual_sync={'schema': 'forged-client-report'})
        self.assertNotIn('visual_sync', job['spec'])
        result = {key: project[key] for key in render_queue.TIMING_FIELDS}
        result.update(attempt_dir=str(folder), visual_sync=report, output_resolution='1080x1920')
        other_project = copy.deepcopy(project)
        other_project['scenes'][0] = 'Watch the tree.'
        other_project['storyboard'][0] = {'visual_kind': 'nature', 'headline': 'Watch the tree.'}
        other = copy.deepcopy(report)
        other['scenes'][0].update(kind='nature', headline='Watch the tree.')
        other['scenes'][0]['caption_segments'][0]['text'] = 'Watch the tree.'
        visual_sync.validate_report(other, other_project)
        forged = dict(result, scenes=other_project['scenes'], storyboard=other_project['storyboard'], visual_sync=other)
        harness.assert_rejected(job, folder, forged)
        self.assertTrue(render_queue.complete(harness.db, job['id'], job['lease_token'], result, harness.root))
        self.assertEqual(harness.account()['used'], 2)
        public = render_queue.get_job(harness.db, harness.uid, job['id'])
        self.assertEqual(public['visual_sync'], report)


class VisualEnvelope(unittest.TestCase):
    def test_mid_light_reference_background_keeps_headline_readable(self):
        self.assertEqual(engine.headline_color('BBBBBB'), '182335')
        self.assertEqual(engine.headline_color('101124'), 'F7F8FC')

    def test_pcm_drives_animation_and_added_hold_frames_are_quiet(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / 'voice.wav'
            pcm = np.concatenate([np.full(3200, 3000, dtype='<i2'), np.zeros(3200, dtype='<i2')])
            with wave.open(str(path), 'wb') as audio:
                audio.setparams((2, 2, 48000, 0, 'NONE', 'not compressed'))
                audio.writeframes(pcm.tobytes())
            envelope = engine.narration_envelope(path, 4)
            self.assertEqual(envelope, [1., 0., 0., 0.])

    def test_long_and_bengali_headlines_keep_all_characters_within_reserved_area(self):
        for headline in ['W' * 72, 'একটি ধারণা থেকে অর্থপূর্ণ গল্প তৈরি করুন',
                         'Choose a model that works for your complete narrated story']:
            layout = engine.headline_layout(headline)
            self.assertEqual(''.join(layout['text'].split()), ''.join(headline.split()))
            self.assertGreaterEqual(layout['font_size'], 34)


@unittest.skipUnless(shutil.which('ffmpeg'), 'FFmpeg required')
class LegacyArtBounds(unittest.TestCase):
    def test_actual_legacy_cube_is_below_headline_and_above_captions(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root)
            def short_voice(text, wav, settings, duration):
                with wave.open(str(wav), 'wb') as out:
                    out.setparams((1, 2, 48000, 0, 'NONE', 'not compressed'))
                    out.writeframes(np.full(14400, 1000, dtype='<i2').tobytes())
                return .3, [(0., .3, text)]
            project = {'scenes': ['A cube.'], 'storyboard': [{'visual': 'cube3d',
                       'headline': 'A long headline leaves clear space for the illustration'}],
                       'target_seconds': 1, 'style': 'cinematic', 'music': False, 'sfx': False,
                       'caption_mode': 'off'}
            filters = []
            original_run = engine.run
            def capture(args, directory):
                if '-vf' in args:
                    filters.append(args[args.index('-vf') + 1])
                return original_run(args, directory)
            with patch.object(engine, 'synthesize', side_effect=short_voice), \
                 patch.object(engine, 'run', side_effect=capture):
                engine.render_video(project, path, projects.STYLES, lambda *args: None)
            # Inspect the actual source transform used by the engine before
            # adding white glyphs; antialiased glyph edges inherit background
            # purple and cannot be classified reliably by hue alone.
            source_filter = filters[0].split(',drawtext=', 1)[0]
            raw = subprocess.check_output(['ffmpeg', '-nostdin', '-v', 'error', '-i', str(path/'0-3d.mp4'),
                '-vf', source_filter,
                '-frames:v', '1', '-threads', '1', '-pix_fmt', 'rgb24', '-f', 'rawvideo', '-'], stderr=subprocess.PIPE)
            pixels = np.frombuffer(raw, np.uint8).reshape(1920, 1080, 3).astype(float)
            foreground = np.max(np.abs(pixels - np.asarray([16, 17, 36])), axis=2) > 20
            ys, xs = np.nonzero(foreground)
            self.assertGreater(len(xs), 100)
            self.assertGreaterEqual(int(ys.min()), 600)
            self.assertLess(int(ys.max()), 1261)


if __name__ == '__main__':
    unittest.main()
