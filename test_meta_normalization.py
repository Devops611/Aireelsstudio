"""Real FFmpeg/FFprobe regression for the measured Meta upload profile.

Five seconds of generated landscape video and 44.1 kHz mono audio are normalized
by production code. No provider, account, renderer service or network is used.
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest
from unittest import mock

import publishing
import providers_meta


@unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'FFmpeg and FFprobe are required')
class MetaNormalization(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temporary = tempfile.TemporaryDirectory(prefix='meta-profile-test-')
        cls.addClassCleanup(cls.temporary.cleanup)
        cls.root = Path(cls.temporary.name)
        cls.uid, cls.pid = 'a' * 32, 'b' * 32
        cls.source = cls.root / cls.uid / 'projects' / cls.pid / 'video.mp4'
        cls.source.parent.mkdir(parents=True)
        cls.output = cls.root / 'normalized.mp4'
        subprocess.run(['ffmpeg', '-nostdin', '-y', '-v', 'error',
            '-f', 'lavfi', '-i', 'testsrc2=size=320x180:rate=24:duration=5',
            '-f', 'lavfi', '-i', 'anoisesrc=color=pink:sample_rate=44100:amplitude=0.1:duration=5:seed=12345',
            '-c:v', 'libx264', '-threads', '2', '-preset', 'ultrafast', '-pix_fmt', 'yuv420p',
            '-c:a', 'aac', '-profile:a', 'aac_low', '-ar', '44100', '-ac', '1', '-b:a', '64k',
            '-t', '5', '-movflags', '+faststart', str(cls.source)],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=30)
        cls.before = publishing.media_info(cls.source)
        publishing.optimize(cls.source, cls.output)
        cls.after = publishing.media_info(cls.output)
        cls.completed = []
        cls.receipt = {'scope': 'Real FFmpeg normalization and FFprobe/bitstream inspection; generated local media only',
            'validated_at': datetime.now(timezone.utc).isoformat(), 'live_provider_calls': 0,
            'ffmpeg_version': subprocess.check_output(['ffmpeg', '-version'], text=True).splitlines()[0],
            'source': cls.before, 'normalized': cls.after,
            'source_sha256': hashlib.sha256(cls.source.read_bytes()).hexdigest(),
            'normalized_sha256': hashlib.sha256(cls.output.read_bytes()).hexdigest()}

    @classmethod
    def tearDownClass(cls):
        cls.receipt['completed_checks'] = cls.completed
        cls.receipt['successful'] = len(cls.completed) == 4
        output = os.getenv('META_NORMALIZATION_REPORT')
        if output:
            path = Path(output)
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(json.dumps(cls.receipt, indent=2, sort_keys=True) + '\n')

    def test_measured_profile_and_duration_are_validated(self):
        self.assertEqual((self.before['audio_sample_rate'], self.before['audio_channels']), (44100, 1))
        self.assertLess(self.before['audio_bit_rate'], 128000)
        expected = {'width': 1080, 'height': 1920, 'fps': 30.0, 'video_codec': 'h264',
                    'pixel_format': 'yuv420p', 'field_order': 'progressive', 'audio_codec': 'aac',
                    'audio_sample_rate': 48000, 'audio_channels': 2, 'audio_profile': 'LC'}
        for key, value in expected.items():
            self.assertEqual(self.after[key], value, key)
        self.assertGreaterEqual(self.after['audio_bit_rate'], 128000)
        self.assertAlmostEqual(self.after['duration'], self.before['duration'], delta=0.08)
        metadata = {'title': 'Normalization fixture', 'description': 'Local test', 'visibility': 'public'}
        targets = {'facebook': {'id': '12001', 'kind': 'page'},
                   'instagram': {'id': '17840001', 'kind': 'instagram', 'page_id': '12001', 'login': 'facebook'}}
        with mock.patch.dict(os.environ, {'META_API_VERSION': 'v27.0'}):
            for provider, target in targets.items():
                self.assertEqual(providers_meta.preflight(provider, metadata, target, self.after)['visibility'], 'public')
        target = {**targets['facebook'], 'target_id': 'c' * 32, 'label': 'Fixture Page', 'generation': 'fixture'}
        with mock.patch.object(publishing.social, 'destination', return_value=target), \
             mock.patch.dict(os.environ, {'META_API_VERSION': 'v27.0', 'ENABLE_LIVE_PUBLISH': '1'}):
            report = publishing.preflight(None, self.root, self.uid,
                {'project': self.pid, 'providers': ['facebook'], 'targets': {'facebook': 'c' * 32},
                 'metadata': {'facebook': metadata}})
        self.assertTrue(report['ready'])
        for key, value in expected.items():
            self.assertEqual(report['normalized_format'][key], value, key)
        self.assertEqual(report['normalized_format']['audio_bit_rate'], 192000)
        self.completed.append('measured_profile_and_duration')

    def test_gops_have_two_second_idr_boundaries(self):
        frames = json.loads(subprocess.check_output(['ffprobe', '-v', 'error', '-select_streams', 'v:0',
            '-skip_frame', 'nokey', '-show_frames', '-show_entries', 'frame=best_effort_timestamp_time,key_frame,pict_type',
            '-of', 'json', str(self.output)], timeout=20))['frames']
        timestamps = [float(frame['best_effort_timestamp_time']) for frame in frames if frame.get('key_frame') == 1]
        self.assertEqual(len(timestamps), 3)
        for actual, expected in zip(timestamps, (0.0, 2.0, 4.0)):
            self.assertAlmostEqual(actual, expected, places=3)
        traced = subprocess.run(['ffmpeg', '-nostdin', '-v', 'trace', '-i', str(self.output), '-map', '0:v:0',
            '-c:v', 'copy', '-bsf:v', 'trace_headers', '-f', 'null', '-'],
            check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, timeout=20).stderr
        idr_count = len(re.findall(r'\bnal_unit_type\s+\S+\s+=\s+5\s*$', traced, flags=re.MULTILINE))
        self.assertGreaterEqual(idr_count, len(timestamps), 'Every GOP must begin with an IDR access point')
        self.receipt.update(keyframe_seconds=timestamps, idr_nal_units=idr_count)
        self.completed.append('two_second_closed_gop_idr_boundaries')

    def test_landscape_image_is_padded_to_portrait(self):
        # The top area is black padding; image content remains in the center.
        def region(crop):
            return subprocess.check_output(['ffmpeg', '-nostdin', '-v', 'error', '-ss', '1', '-i', str(self.output),
                '-map', '0:v:0', '-vf', crop + ',format=rgb24', '-frames:v', '1', '-f', 'rawvideo', 'pipe:1'], timeout=20)
        padding = region('crop=8:8:540:100')
        center = region('crop=64:64:508:928')
        self.assertTrue(padding and center)
        self.assertLessEqual(max(padding), 8)
        self.assertGreater(max(center), 32)
        self.receipt['landscape_padding_verified'] = True
        self.completed.append('whole_image_padding')

    def test_missing_audio_is_rejected_in_preflight_without_inventing_track(self):
        no_audio = self.root / 'no-audio.mp4'
        subprocess.run(['ffmpeg', '-nostdin', '-y', '-v', 'error', '-i', str(self.source),
                        '-map', '0:v:0', '-c:v', 'copy', '-an', str(no_audio)],
                       check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, timeout=20)
        info = publishing.media_info(no_audio)
        self.assertEqual(info['audio_codec'], 'none')
        self.assertEqual((info['audio_sample_rate'], info['audio_channels'], info['audio_bit_rate']), (0, 0, 0))
        original = self.source.read_bytes()
        self.source.write_bytes(no_audio.read_bytes())
        try:
            target = {'id': '12001', 'kind': 'page', 'target_id': 'c' * 32, 'label': 'Fixture Page', 'generation': 'fixture'}
            with mock.patch.object(publishing.social, 'destination', return_value=target), \
                 mock.patch.dict(os.environ, {'META_API_VERSION': 'v27.0', 'ENABLE_LIVE_PUBLISH': '1'}):
                report = publishing.preflight(None, self.root, self.uid,
                    {'project': self.pid, 'providers': ['facebook'], 'targets': {'facebook': 'c' * 32},
                     'metadata': {'facebook': {'title': 'No audio fixture', 'visibility': 'public'}}})
            self.assertFalse(report['ready'])
            self.assertIn('existing audio track', ' '.join(report['platforms'][0]['issues']))
            self.assertEqual(report['normalized_format']['audio_codec'], 'none')
            self.assertEqual(report['normalized_format']['audio_channels'], 0)
        finally:
            self.source.write_bytes(original)
        self.receipt['missing_audio_rejected_before_queueing'] = True
        self.completed.append('no_audio_rejected_early')


if __name__ == '__main__':
    unittest.main()
