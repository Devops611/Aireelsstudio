"""Check full-text preservation and real pixel bounds above the caption region."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unicodedata
import unittest
from unittest.mock import patch

import numpy as np

import engine


_FONT_CANDIDATES = {
    'en': (
        Path('/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf'),
        Path('/usr/share/fonts/dejavu-sans-fonts/DejaVuSans.ttf'),
        Path('/usr/share/fonts/TTF/DejaVuSans.ttf'),
    ),
    'bn': (
        Path('/usr/share/fonts/truetype/noto/NotoSansBengali-Regular.ttf'),
        Path('/usr/share/fonts/google-noto/NotoSansBengali-Regular.ttf'),
        Path('/usr/share/fonts/google-noto-sans-bengali/NotoSansBengali-Regular.ttf'),
        Path('/usr/share/fonts/noto/NotoSansBengali-Regular.ttf'),
    ),
}


def _find_font(language):
    return next((path for path in _FONT_CANDIDATES.get(language, ()) if path.is_file()), None)


LONG_SCENE = ('The studio will explain the mismatch instead of cutting the sentence in the middle. '
              'When the voice fits, the remaining time gives each scene room to breathe. '
              'The final video uses the chosen duration while preserving the complete spoken story. '
              'Background music can add continuity between scenes.')
BENGALI_SCENE = ('বাংলা ভাষায় সম্পূর্ণ গল্প বলুন। ' * 12)[:300]
CASES = [('long_scene', LONG_SCENE, 'en'), ('wide_token', 'W' * 300, 'en'),
         ('wide_symbols', '@%&' * 100, 'en'), ('bengali', BENGALI_SCENE, 'bn')]


class SceneLayout(unittest.TestCase):
    def test_three_hundred_characters_fit_without_dropping_any_content(self):
        for name, text, language in CASES:
            with self.subTest(name=name):
                layout = engine.scene_text_layout(text)
                self.assertEqual(''.join(layout['text'].split()), ''.join(text.split()))
                self.assertLessEqual(layout['estimated_width'], engine.SCENE_TEXT_BOX[2])
                self.assertLessEqual(layout['estimated_height'], engine.SCENE_TEXT_BOX[3])
                self.assertGreaterEqual(layout['font_size'], 28)
                self.assertNotIn('…', layout['text'])

    def test_bengali_marks_and_joined_consonants_are_not_split_from_their_bases(self):
        text = 'ক্ষমতা' * 50
        layout = engine.scene_text_layout(text)
        self.assertEqual(layout['text'].replace('\n', ''), text)
        for line in layout['text'].splitlines():
            self.assertFalse(unicodedata.category(line[0]).startswith('M'))
            self.assertNotEqual(unicodedata.combining(line[-1]), 9)
            self.assertNotEqual(line[-1], '\u200d')

    def test_resolve_font_arg_handles_os_layouts_and_windows_escaping(self):
        rocky = '/usr/share/fonts/dejavu-sans-fonts/DejaVuSans.ttf'
        debian = '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf'
        with patch.object(engine.Path, 'is_file', autospec=True, side_effect=lambda p: str(p) == rocky):
            self.assertEqual(engine._resolve_font_arg('en'), f'fontfile={rocky}')
        with patch.object(engine.Path, 'is_file', autospec=True, side_effect=lambda p: str(p) == debian):
            self.assertEqual(engine._resolve_font_arg('en'), f'fontfile={debian}')
        with patch.object(engine, '_EN_FONT_CANDIDATES', (r'C:\Windows\Fonts\arial.ttf',)), \
                patch.object(engine.Path, 'is_file', return_value=True):
            self.assertEqual(engine._resolve_font_arg('en'),
                             r'fontfile=C\:\\Windows\\Fonts\\arial.ttf')
        with patch.object(engine.Path, 'is_file', return_value=False):
            self.assertEqual(engine._resolve_font_arg('en'), "font='DejaVu Sans'")
            self.assertEqual(engine._resolve_font_arg('bn'), "font='Noto Sans Bengali'")


@unittest.skipUnless(shutil.which('ffmpeg') and _find_font('en') is not None,
                     'FFmpeg and the deployed English font are required')
class RealSceneBounds(unittest.TestCase):
    def _assert_glyph_bounds(self, root, name, text, font, zoom):
        layout = engine.scene_text_layout(text)
        (root / 'text.txt').write_text(layout['text'], encoding='utf-8')
        vf = (f"drawtext=fontfile={font}:textfile=text.txt:expansion=none:fontcolor=white:"
              f"fontsize={layout['font_size']}:line_spacing={layout['line_spacing']}:"
              f"x='(w-tw)/2':y='{engine.SCENE_TEXT_BOX[1]}+({engine.SCENE_TEXT_BOX[3]}-th)/2'")
        if zoom:
            vf += ",zoompan=z=1.12:x='iw/2-iw/zoom/2':y='ih/2-ih/zoom/2':d=1:s=1080x1920:fps=30"
        raw = subprocess.check_output(['ffmpeg', '-nostdin', '-v', 'error', '-f', 'lavfi', '-i',
            'color=black:s=1080x1920:r=30', '-vf', vf, '-frames:v', '1', '-threads', '1',
            '-pix_fmt', 'rgb24', '-f', 'rawvideo', 'pipe:1'], cwd=root, stderr=subprocess.PIPE, timeout=30)
        pixels = np.frombuffer(raw, dtype=np.uint8).reshape(1920, 1080, 3)
        ys, xs = np.nonzero(pixels.max(axis=2) > 96)
        self.assertGreater(len(xs), 100)
        if zoom:
            self.assertGreaterEqual(int(xs.min()), 0)
            self.assertLess(int(xs.max()), 1080)
            self.assertGreaterEqual(int(ys.min()), 240)
            self.assertLess(int(ys.max()), 1400)
        else:
            self.assertGreaterEqual(int(xs.min()), 100)
            self.assertLess(int(xs.max()), 980)
            self.assertGreaterEqual(int(ys.min()), 330)
            self.assertLess(int(ys.max()), 1350)
        return {'case': name, 'zoom': zoom, 'font_size': layout['font_size'],
                'bounds': [int(xs.min()), int(ys.min()), int(xs.max()), int(ys.max())]}

    def test_actual_glyph_pixels_stay_in_body_box_including_wide_tokens_and_bengali(self):
        results = []
        with tempfile.TemporaryDirectory(prefix='scene-layout-') as directory:
            root = Path(directory)
            for name, text, language in CASES:
                font = _find_font(language)
                if font is None:
                    continue
                for zoom in (False, True):
                    with self.subTest(name=name, zoom=zoom):
                        results.append(self._assert_glyph_bounds(root, name, text, font, zoom))
        destination = os.getenv('SCENE_LAYOUT_REPORT')
        if destination:
            import json
            path = Path(destination)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps({'scope': 'Real FFmpeg glyph pixels in deployed fonts; no audio or duration changes',
                                        'passed': True, 'checks': results}, indent=2) + '\n')

    @unittest.skipUnless(_find_font('bn') is not None,
                         'NotoSansBengali-Regular.ttf is required for Bengali pixel bounds')
    def test_bengali_glyph_pixels_stay_in_body_box(self):
        font = _find_font('bn')
        with tempfile.TemporaryDirectory(prefix='scene-layout-bn-') as directory:
            root = Path(directory)
            for zoom in (False, True):
                with self.subTest(zoom=zoom):
                    self._assert_glyph_bounds(root, 'bengali', BENGALI_SCENE, font, zoom)


if __name__ == '__main__':
    unittest.main()
