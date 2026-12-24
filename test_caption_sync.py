"""Caption regressions: real pauses, provenance, complete script and safe pixels."""
import os
from pathlib import Path
import math
import re
import shutil
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unicodedata
import unittest
from unittest.mock import patch

import numpy as np

import voice


_DEJAVU_FONT_CANDIDATES = (
    Path('/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf'),
    Path('/usr/share/fonts/dejavu-sans-fonts/DejaVuSans.ttf'),
    Path('/usr/share/fonts/TTF/DejaVuSans.ttf'),
)


def _find_dejavu_font():
    return next((path for path in _DEJAVU_FONT_CANDIDATES if path.is_file()), None)


class Capture:
    def write_text(self, text, encoding):
        self.text = text


def ass_seconds(value):
    hours, minutes, seconds = value.split(':')
    return int(hours) * 3600 + int(minutes) * 60 + float(seconds)


def events(capture):
    result = []
    for line in capture.text.splitlines():
        if line.startswith('Dialogue:'):
            fields = line.split(',', 9)
            result.append((ass_seconds(fields[1]), ass_seconds(fields[2]), fields[9]))
    return result


class CaptionSync(unittest.TestCase):
    def test_sentence_chunks_do_not_leave_an_orphan_final_word(self):
        text = 'Connection ready. Turn one clear idea into a video.'
        words = voice.estimated_word_timings(text, 3.479625)
        groups = voice._groups(words)
        self.assertEqual([' '.join(w[2] for w in group) for group in groups],
                         ['Connection ready.', 'Turn one clear idea', 'into a video.'])
        self.assertEqual([item for group in groups for item in group], list(words))

    def test_six_hundred_millisecond_pause_does_not_highlight_next_word_early(self):
        output = Capture()
        report = voice.captions(output, [(0, .2, 'first'), (.8, 1, 'second')], 'en', 'karaoke')
        schedule = events(output)
        for time, expected in ((.1, ['first']), (.5, []), (.9, ['second'])):
            active = [text for start, end, text in schedule if start <= time < end]
            self.assertEqual(len(active), 1)
            self.assertEqual(re.findall(r'\{\\1c&H00E8FF&\}(\w+)', active[0]), expected)
        self.assertEqual(report['timing_source'], 'provided_timestamps')
        self.assertEqual(report['segments'], [{'start': 0., 'end': 1., 'text': 'first second'}])

    def test_rounding_word_boundaries_does_not_accumulate_between_words(self):
        words = [(index * .018, index * .018 + .011, f'w{index}') for index in range(30)]
        output = Capture()
        voice.captions(output, words, 'en', 'karaoke')
        actual = {}
        for start, end, text in events(output):
            for word in re.findall(r'\{\\1c&H00E8FF&\}(w\d+)', text):
                actual[word] = start
        self.assertEqual(len(actual), len(words))
        for start, _, word in words:
            self.assertLessEqual(abs(start - actual[word]), .005000001)

    def test_estimates_use_plain_phrases_with_complete_source_and_warning(self):
        text = 'Connection ready. Turn one clear idea into a video.'
        words = voice.estimated_word_timings(text, 3.479625)
        output = Capture()
        report = voice.captions(output, words, 'en', 'karaoke')
        self.assertIsInstance(words, list)
        self.assertEqual(words.precision, 'estimated')
        self.assertEqual(report['requested_mode'], 'karaoke')
        self.assertEqual(report['effective_mode'], 'plain')
        self.assertEqual(report['timing_source'], 'estimated_duration')
        self.assertTrue(any('Karaoke' in note for note in report['warnings']))
        self.assertNotIn(voice._ASS_HIGHLIGHT, output.text)
        self.assertEqual(' '.join(segment['text'] for segment in report['segments']), text)
        self.assertEqual(words[-1][1], 3.479625)

    def test_off_mode_still_returns_all_subtitle_phrases(self):
        text = 'Keep every word. This remains downloadable when captions are off.'
        output = Capture()
        report = voice.captions(output, voice.estimated_word_timings(text, 4), 'en', 'off')
        self.assertEqual(report['effective_mode'], 'off')
        self.assertEqual(' '.join(segment['text'] for segment in report['segments']), text)
        self.assertFalse(events(output))

    def test_edge_boundaries_retain_original_case_and_punctuation(self):
        words = voice.source_word_timings('Keep Every Word!', 1,
                                         [(0, .2, 'keep'), (.3, .5, 'every'), (.6, .9, 'word')],
                                         'edge_word_boundary')
        self.assertEqual([cue[2] for cue in words], ['Keep', 'Every', 'Word!'])
        self.assertEqual((words.source, words.precision), ('edge_word_boundary', 'word'))
        self.assertEqual([cue[:2] for cue in words], [(0., .2), (.3, .5), (.6, .9)])

    def test_whisper_matching_is_transcription_and_preserves_source_words(self):
        words = voice.source_word_timings('Your MODEL.', 1,
                                         [(0, .4, 'your'), (.6, .9, 'model')], 'whisper_transcription')
        self.assertEqual([cue[2] for cue in words], ['Your', 'MODEL.'])
        self.assertEqual(words.source, 'whisper_transcription')
        self.assertTrue(any('not forced' in warning for warning in words.warnings))

    def test_whisper_wrong_or_missing_word_falls_back_without_rewriting(self):
        text = 'Choose your own model.'
        fixtures = [[(0, .2, 'Choose'), (.2, .4, 'your'), (.4, .6, 'on'), (.6, .8, 'model')],
                    [(0, .2, 'Choose'), (.2, .4, 'your')]]
        for fixture in fixtures:
            with self.subTest(fixture=fixture):
                words = voice.source_word_timings(text, 1, fixture, 'whisper_transcription')
                self.assertEqual(words.source, 'estimated_duration')
                self.assertEqual(' '.join(cue[2] for cue in words), text)
                self.assertTrue(any('did not match' in warning for warning in words.warnings))

    def test_invalid_native_timings_fall_back_to_complete_original_script(self):
        text = 'Complete original sentence.'
        words = voice.source_word_timings(text, 1, [(0, float('nan'), 'Complete')], 'edge_word_boundary')
        self.assertEqual(words.source, 'estimated_duration')
        self.assertEqual(' '.join(cue[2] for cue in words), text)
        self.assertTrue(any('invalid' in warning for warning in words.warnings))

    def test_invalid_cues_are_rejected_before_ass_is_written(self):
        bad = [[], [(0, 1)], [(-.1, 1, 'word')], [(0, 0, 'word')],
               [(1, .1, 'word')], [(False, 1, 'word')], [(0, float('inf'), 'word')],
               [(float('nan'), 1, 'word')], [(0, 1, '')], [(0, 1, 'bad\x00word')],
               [(0, .5, 'first'), (.4, 1, 'second')],
               [(1, 1.5, 'first'), (0, .5, 'second')], [(0, 1.1, 'word')]]
        for cues in bad:
            with self.subTest(cues=cues):
                output = Capture()
                with self.assertRaises(ValueError):
                    voice.captions(output, voice.WordTimings(cues, duration_seconds=1), 'en', 'plain')
                self.assertFalse(hasattr(output, 'text'))

    def test_small_endpoint_rounding_is_bounded_to_measured_audio(self):
        checked = voice.validate_word_timings([(0, 1.0001, 'word')], 1)
        self.assertEqual(checked, [(0., 1., 'word')])

    def test_mutated_cues_cannot_drop_original_words(self):
        words = voice.estimated_word_timings('Keep every word.', 2)
        words.pop()
        with self.assertRaisesRegex(ValueError, 'complete original'):
            voice.captions(Capture(), words, 'en', 'plain')

    def test_bengali_graphemes_and_phrase_text_survive_wrapping(self):
        text = 'বাংলা ভাষায় সম্পূর্ণ গল্প বলুন। ক্ষমতা ও স্বাধীনতা অক্ষুণ্ণ রাখুন।'
        words = voice.estimated_word_timings(text, 5)
        output = Capture()
        report = voice.captions(output, words, 'bn', 'karaoke')
        self.assertEqual(' '.join(segment['text'] for segment in report['segments']), text)
        self.assertIn('Noto Sans Bengali', output.text)
        for group in voice._groups(words):
            lines, size = voice._layout(group)
            self.assertLessEqual(len(lines) * math.ceil(size * 1.65), voice._CAPTION_HEIGHT)
            for line in lines:
                rendered = ' '.join(part for _, part in line)
                self.assertLessEqual(voice._units(rendered) * size, voice._CAPTION_WIDTH + 1e-8)
                self.assertFalse(unicodedata.category(rendered[0]).startswith('M'))
                self.assertNotEqual(unicodedata.combining(rendered[-1]), 9)

    def test_literal_ass_text_is_preserved_without_override_injection(self):
        text = r'Read {visible} \N {\p1} exactly.'
        output = Capture()
        report = voice.captions(output, voice.estimated_word_timings(text, 3), 'en', 'plain')
        self.assertEqual(' '.join(segment['text'] for segment in report['segments']), text)
        self.assertNotIn(r'{\p1}', output.text)
        self.assertIn(r'\{visible\}', output.text)
        self.assertIn('\\\u2060N', output.text)

    def test_pathological_unbroken_token_is_never_silently_truncated(self):
        text = 'W' * 300
        words = voice.estimated_word_timings(text, 3)
        with self.assertRaisesRegex(ValueError, 'cannot fit safely'):
            voice.captions(Capture(), words, 'en', 'plain')
        report = voice.captions(Capture(), words, 'en', 'off')
        self.assertEqual(report['segments'][0]['text'], text)

    def test_offline_synthesize_returns_labeled_list_without_altering_voice_arguments(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'voice.wav'
            with patch.object(voice.shutil, 'which', return_value='/usr/bin/espeak'), \
                    patch.object(voice.subprocess, 'run') as run:
                length, words = voice.synthesize('Keep every word.', path,
                                                {'language': 'en', 'speed': 0}, lambda _: 2.0)
            self.assertEqual(length, 2)
            self.assertIsInstance(words, voice.WordTimings)
            self.assertEqual(words.source, 'estimated_duration')
            self.assertEqual(words.original_text, 'Keep every word.')
            self.assertEqual(run.call_args.args[0][-2:], ['--', 'Keep every word.'])

    def test_whisper_synthesize_routes_transcription_through_source_preservation(self):
        recognized = [SimpleNamespace(start=0, end=.3, word='wrong'),
                      SimpleNamespace(start=.4, end=.8, word='story')]
        model = SimpleNamespace(transcribe=lambda *args, **kwargs:
                                ([SimpleNamespace(words=recognized)], None))
        module = SimpleNamespace(WhisperModel=lambda *args, **kwargs: model)
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(voice.shutil, 'which', return_value='/usr/bin/espeak'), \
                    patch.object(voice.subprocess, 'run'), \
                    patch.dict(sys.modules, {'faster_whisper': module}):
                _, words = voice.synthesize('Original story.', Path(directory) / 'voice.wav',
                                            {'alignment': 'whisper'}, lambda _: 1.)
        self.assertEqual(words.source, 'estimated_duration')
        self.assertEqual(' '.join(cue[2] for cue in words), 'Original story.')

    def test_whisper_model_is_cached_and_cpu_threads_bounded(self):
        init_calls = []
        recognized = [SimpleNamespace(start=0., end=.4, word='Original'),
                      SimpleNamespace(start=.5, end=.9, word='story.')]

        class FakeWhisperModel:
            def __init__(self, *args, **kwargs):
                init_calls.append((args, kwargs))

            def transcribe(self, *args, **kwargs):
                return [SimpleNamespace(words=recognized)], None

        module = SimpleNamespace(WhisperModel=FakeWhisperModel)
        with tempfile.TemporaryDirectory() as directory:
            with patch.object(voice.shutil, 'which', return_value='/usr/bin/espeak'), \
                    patch.object(voice.subprocess, 'run'), \
                    patch.dict(sys.modules, {'faster_whisper': module}), \
                    patch.dict(os.environ, {'WHISPER_MODEL': 'base'}):
                _, first = voice.synthesize('Original story.', Path(directory) / 's1.wav',
                                            {'alignment': 'whisper'}, lambda _: 1.)
                _, second = voice.synthesize('Original story.', Path(directory) / 's2.wav',
                                             {'alignment': 'whisper'}, lambda _: 1.)
        self.assertEqual(len(init_calls), 1)
        kwargs = init_calls[0][1]
        self.assertEqual(kwargs.get('device'), 'cpu')
        self.assertEqual(kwargs.get('compute_type'), 'int8')
        self.assertIn('cpu_threads', kwargs)
        self.assertGreaterEqual(kwargs['cpu_threads'], 1)
        self.assertLessEqual(kwargs['cpu_threads'], 2)
        self.assertEqual(first.source, 'whisper_transcription')
        self.assertEqual(second.source, 'whisper_transcription')

    def test_edge_tts_retry_clears_partial_word_boundaries(self):
        attempts = {'count': 0}

        class FlakyCommunicate:
            def __init__(self, text, voice_name, rate='+0%', boundary='WordBoundary'):
                self.text = text

            async def stream(self):
                attempts['count'] += 1
                yield {'type': 'audio', 'data': b'ID3-partial'}
                yield {'type': 'WordBoundary', 'offset': 0, 'duration': 2000000, 'text': 'Keep'}
                if attempts['count'] == 1:
                    raise RuntimeError('transient edge websocket error')
                yield {'type': 'WordBoundary', 'offset': 3000000, 'duration': 4000000, 'text': 'word.'}

        module = SimpleNamespace(Communicate=FlakyCommunicate)
        with tempfile.TemporaryDirectory() as directory:
            wav = Path(directory) / 'edge.wav'
            with patch.object(voice.subprocess, 'run') as run, \
                    patch.dict(sys.modules, {'edge_tts': module}):
                length, words = voice.synthesize(
                    'Keep word.', wav, {'voice_provider': 'edge', 'language': 'en'}, lambda _: 1.0)
        self.assertEqual(attempts['count'], 2)
        self.assertEqual(length, 1.0)
        self.assertEqual(words.source, 'edge_word_boundary')
        self.assertEqual([cue[2] for cue in words], ['Keep', 'word.'])
        self.assertEqual(run.call_count, 1)

    def test_whisper_decodes_existing_wav_to_float32_ndarray(self):
        transcribe_calls = []
        recognized = [SimpleNamespace(start=0., end=.4, word='Original'),
                      SimpleNamespace(start=.5, end=.9, word='story.')]

        class FakeWhisperModel:
            def __init__(self, *args, **kwargs):
                pass

            def transcribe(self, audio, *args, **kwargs):
                transcribe_calls.append((audio, kwargs))
                return [SimpleNamespace(words=recognized)], None

        pcm_f32 = np.array([0.1, -0.2, 0.3, -0.4], dtype=np.float32).tobytes()
        module = SimpleNamespace(WhisperModel=FakeWhisperModel)
        with tempfile.TemporaryDirectory() as directory:
            wav = Path(directory) / 'voice.wav'
            wav.write_bytes(b'RIFF-stub')
            with patch.object(voice.shutil, 'which', return_value='/usr/bin/espeak'), \
                    patch.object(voice.subprocess, 'run'), \
                    patch.object(voice.subprocess, 'check_output', return_value=pcm_f32) as check_out, \
                    patch.dict(sys.modules, {'faster_whisper': module}):
                _, words = voice.synthesize('Original story.', wav, {'alignment': 'whisper'}, lambda _: 1.)
        self.assertEqual(check_out.call_count, 1)
        self.assertEqual(len(transcribe_calls), 1)
        audio_arg, _ = transcribe_calls[0]
        self.assertIsInstance(audio_arg, np.ndarray)
        self.assertEqual(audio_arg.dtype, np.float32)
        self.assertEqual(audio_arg.ndim, 1)
        self.assertEqual(len(audio_arg), 4)
        self.assertEqual(words.source, 'whisper_transcription')


@unittest.skipUnless(shutil.which('ffmpeg') and _find_dejavu_font() is not None,
                     'FFmpeg/libass and the deployed caption font are required')
class RealCaptionPixels(unittest.TestCase):
    def render(self, root, time):
        data = subprocess.check_output([
            'ffmpeg', '-nostdin', '-v', 'error', '-f', 'lavfi', '-i', 'color=black:s=1080x1920:r=30',
            '-vf', f'setpts=PTS+{time}/TB,ass=captions.ass', '-frames:v', '1', '-threads', '1',
            '-pix_fmt', 'rgb24', '-f', 'rawvideo', 'pipe:1'], cwd=root, stderr=subprocess.PIPE, timeout=30)
        return np.frombuffer(data, dtype=np.uint8).reshape(1920, 1080, 3)

    def test_pause_has_no_premature_highlight_in_actual_libass_pixels(self):
        with tempfile.TemporaryDirectory(prefix='caption-pause-') as directory:
            root = Path(directory)
            voice.captions(root / 'captions.ass', [(0, .2, 'first'), (.8, 1, 'second')], 'en', 'karaoke')
            counts = []
            for moment in (.1, .5, .9):
                pixels = self.render(root, moment).astype(np.int16)
                accent = (pixels[:, :, 0] > 160) & (pixels[:, :, 1] > 150) & (pixels[:, :, 2] < 100)
                counts.append(int(accent.sum()))
            self.assertGreater(counts[0], 100)
            self.assertEqual(counts[1], 0)
            self.assertGreater(counts[2], 100)

    def test_literal_braced_text_is_visible_and_kept_in_safe_caption_region(self):
        with tempfile.TemporaryDirectory(prefix='caption-escape-') as directory:
            root = Path(directory)
            voice.captions(root / 'captions.ass', [(0, 1, '{Visible}')], 'en', 'plain')
            pixels = self.render(root, .2)
            ys, xs = np.nonzero(pixels.max(axis=2) > 180)
            self.assertGreater(len(xs), 500, 'Braced user text must not disappear as an ASS override')
            self.assertGreaterEqual(int(xs.min()), 100)
            self.assertLess(int(xs.max()), 980)
            self.assertGreaterEqual(int(ys.min()), 1370)
            self.assertLess(int(ys.max()), 1670)


if __name__ == '__main__':
    unittest.main()
