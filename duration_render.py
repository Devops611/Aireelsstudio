"""Frame and sample timing for renders; independent of encoder GOP intervals.

Narration is measured after lossless conversion to 48 kHz PCM. Every video frame
therefore has exactly 1,600 audio samples at 30 fps. Speech is never shortened to
meet a target: a plan that cannot fit fails before the visual work starts.
"""
from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal, InvalidOperation, ROUND_CEILING
from fractions import Fraction
import json
import math
from pathlib import Path
import subprocess
import wave

from duration_policy import FPS, MAX_VIDEO_SECONDS, validate_pacing_mode, validate_target

SAMPLE_RATE = 48000
CHANNELS = 2
SAMPLE_WIDTH = 2
SAMPLES_PER_FRAME = SAMPLE_RATE // FPS
TARGET_TAIL_SAMPLES = SAMPLE_RATE // 10
AUTO_TAIL_SAMPLES = SAMPLE_RATE * 55 // 100


class DurationFitError(ValueError):
    """A measured narration/timeline cannot fit without discarding speech."""

    def __init__(self, required_frames, target_seconds=None, pacing_mode='exact'):
        self.required_frames = int(required_frames)
        self.target_seconds = validate_target(target_seconds)
        self.pacing_mode = validate_pacing_mode(pacing_mode, self.target_seconds)
        self.required_seconds = math.ceil(self.required_frames / FPS)
        available = self.target_seconds or MAX_VIDEO_SECONDS
        if self.required_seconds > MAX_VIDEO_SECONDS:
            message = (f'The complete narration and scene minimums need at least '
                       f'{self.required_seconds} seconds, exceeding the 4-minute '
                       f'({MAX_VIDEO_SECONDS}-second) limit. Shorten the script or '
                       'reduce scene minimums. No narration was cut.')
        else:
            label = 'maximum duration' if self.pacing_mode == 'natural' else 'duration'
            message = (f'The complete narration and scene minimums need at least '
                       f'{self.required_seconds} seconds, but the selected {label} '
                       f'is {available} seconds. Choose at least {self.required_seconds} '
                       f'seconds (maximum {MAX_VIDEO_SECONDS}), or shorten the script '
                       'or reduce scene minimums. No narration was cut.')
        super().__init__(message)

    def receipt(self):
        return {'code': 'duration_does_not_fit', 'required_frames': self.required_frames,
                'target_seconds': self.target_seconds, 'pacing_mode': self.pacing_mode}


class OutputTimingError(ValueError):
    """An encoded artifact failed the independently measured timing checks."""

    def __init__(self):
        super().__init__('The rendered video did not pass its duration check. '
                         'No finished video was accepted. Retry the render or '
                         'contact the studio administrator.')

    def receipt(self):
        return {'code': 'output_timing_invalid'}


def failure_message(receipt):
    """Decode only known structured failures; never expose child log text."""
    if not isinstance(receipt, dict):
        return None
    if receipt.get('code') == 'output_timing_invalid':
        return str(OutputTimingError())
    if receipt.get('code') == 'duration_does_not_fit':
        required = receipt.get('required_frames')
        if type(required) is not int or not 1 <= required <= FPS * 1000000:
            return None
        try:
            return str(DurationFitError(required, receipt.get('target_seconds'),
                                        receipt.get('pacing_mode', 'exact')))
        except (ValueError, TypeError):
            return None
    return None


@dataclass(frozen=True)
class TimingPlan:
    scene_frames: tuple[int, ...]
    speech_samples: tuple[int, ...]
    target_seconds: int | None
    pacing_mode: str = 'exact'

    @property
    def total_frames(self):
        return sum(self.scene_frames)

    @property
    def total_samples(self):
        return self.total_frames * SAMPLES_PER_FRAME

    def receipt(self):
        scenes = []
        for index, (frames, samples) in enumerate(zip(self.scene_frames, self.speech_samples)):
            scenes.append({'scene': index + 1, 'frames': frames, 'duration': frames / FPS,
                           'narration_seconds': samples / SAMPLE_RATE,
                           'added_hold_seconds': (frames * SAMPLES_PER_FRAME - samples) / SAMPLE_RATE})
        return {'actual_durations': [frames / FPS for frames in self.scene_frames],
                'duration': self.total_frames / FPS, 'actual_frames': self.total_frames,
                'target_seconds': self.target_seconds, 'fps': FPS,
                'narration_seconds': round(sum(self.speech_samples) / SAMPLE_RATE, 6),
                'timing_mode': ('natural' if self.pacing_mode == 'natural' else
                                'target' if self.target_seconds is not None else 'auto'),
                'pacing_mode': self.pacing_mode,
                'added_hold_seconds': round((self.total_samples - sum(self.speech_samples)) / SAMPLE_RATE, 6),
                'unused_target_seconds': (None if self.target_seconds is None else
                                          round(self.target_seconds - self.total_frames / FPS, 6)),
                'scene_timing': scenes}


def allocate_frames(speech_samples, scene_minimums, target_seconds=None, pacing_mode='exact'):
    """Keep all speech/minima; only exact targets distribute their spare frames."""
    target = validate_target(target_seconds)
    mode = validate_pacing_mode(pacing_mode, target)
    if not speech_samples or len(speech_samples) != len(scene_minimums):
        raise ValueError('Narration measurements must match every scene')
    tail = TARGET_TAIL_SAMPLES if target is not None and mode == 'exact' else AUTO_TAIL_SAMPLES
    required = []
    for samples, minimum in zip(speech_samples, scene_minimums):
        if type(samples) is not int or samples <= 0:
            raise ValueError('Every scene must have measurable narration audio')
        try:
            value = Decimal(str(minimum))
            if not value.is_finite() or not 0 <= value <= MAX_VIDEO_SECONDS:
                raise ValueError()
            minimum_frames = int((value * FPS).to_integral_value(rounding=ROUND_CEILING))
        except (InvalidOperation, ValueError, TypeError):
            raise ValueError('Scene minimum duration must be between 0 and 240 seconds') from None
        speech_frames = (samples + tail + SAMPLES_PER_FRAME - 1) // SAMPLES_PER_FRAME
        required.append(max(minimum_frames, speech_frames))
    total_required = sum(required)
    if mode == 'natural' and total_required < FPS:
        # Natural output is at least one second. This only adds a short hold;
        # it never changes the voice or stretches the output to the maximum.
        required[-1] += FPS - total_required
        total_required = FPS
    budget = (target or MAX_VIDEO_SECONDS) * FPS
    if total_required > budget:
        raise DurationFitError(total_required, target, mode)
    if target is not None and mode == 'exact':
        spare = budget - total_required
        weight = sum(speech_samples)
        shares = [divmod(spare * samples, weight) for samples in speech_samples]
        frames = [need + share[0] for need, share in zip(required, shares)]
        remaining = budget - sum(frames)
        order = sorted(range(len(frames)), key=lambda i: (-shares[i][1], i))
        for i in order[:remaining]:
            frames[i] += 1
    else:
        frames = required
    return TimingPlan(tuple(frames), tuple(speech_samples), target, mode)


def pcm_samples(path):
    with wave.open(str(path), 'rb') as audio:
        if (audio.getframerate(), audio.getnchannels(), audio.getsampwidth(), audio.getcomptype()) != (
                SAMPLE_RATE, CHANNELS, SAMPLE_WIDTH, 'NONE'):
            raise ValueError('Narration must be lossless 48 kHz stereo PCM before timing')
        samples = audio.getnframes()
    if samples <= 0:
        raise ValueError('Narration audio is empty')
    return samples


def assemble_narration(output, paths, plan):
    """Stream every speech sample into its scene slot and pad only with silence."""
    if len(paths) != len(plan.scene_frames):
        raise ValueError('Narration files must match the timing plan')
    block_frames = SAMPLE_RATE
    silent_block = b'\0' * (block_frames * CHANNELS * SAMPLE_WIDTH)
    with wave.open(str(output), 'wb') as joined:
        joined.setparams((CHANNELS, SAMPLE_WIDTH, SAMPLE_RATE, 0, 'NONE', 'not compressed'))
        for path, measured, frames in zip(paths, plan.speech_samples, plan.scene_frames):
            if pcm_samples(path) != measured or measured > frames * SAMPLES_PER_FRAME:
                raise ValueError('Narration audio changed after timing was measured')
            received = 0
            with wave.open(str(path), 'rb') as speech:
                while True:
                    chunk = speech.readframes(block_frames)
                    if not chunk:
                        break
                    received += len(chunk)
                    joined.writeframesraw(chunk)
            if received != measured * CHANNELS * SAMPLE_WIDTH:
                raise ValueError('Narration audio is incomplete')
            silence = frames * SAMPLES_PER_FRAME - measured
            while silence:
                count = min(silence, block_frames)
                joined.writeframesraw(silent_block[:count * CHANNELS * SAMPLE_WIDTH])
                silence -= count


def verify_output(path, expected_frames, target_seconds=None, pacing_mode='exact'):
    """Count decoded frames and check stream and container durations before ready."""
    try:
        target = validate_target(target_seconds)
        mode = validate_pacing_mode(pacing_mode, target)
        if (type(expected_frames) is not int or not 1 <= expected_frames <= MAX_VIDEO_SECONDS * FPS
                or (mode == 'natural' and expected_frames < FPS)
                or (target is not None and expected_frames > target * FPS)
                or (target is not None and mode == 'exact' and expected_frames != target * FPS)):
            raise ValueError()
        data = json.loads(subprocess.check_output([
            'ffprobe', '-v', 'error', '-count_frames', '-show_entries',
            'stream=codec_type,nb_read_frames,r_frame_rate,avg_frame_rate,duration_ts,time_base,start_time:'
            'format=duration', '-of', 'json', str(Path(path))], stderr=subprocess.PIPE, timeout=120))
        video = next(stream for stream in data['streams'] if stream['codec_type'] == 'video')
        audio = next(stream for stream in data['streams'] if stream['codec_type'] == 'audio')
        video_length = int(video['duration_ts']) * Fraction(video['time_base'])
        audio_length = int(audio['duration_ts']) * Fraction(audio['time_base'])
        container_length = Decimal(data['format']['duration'])
        expected = Fraction(expected_frames, FPS)
        if (int(video['nb_read_frames']) != expected_frames
                or Fraction(video['r_frame_rate']) != FPS
                or Fraction(video['avg_frame_rate']) != FPS
                or video_length != expected
                or Decimal(video.get('start_time', '0')) != 0
                or not container_length.is_finite()
                or not 0 < container_length <= MAX_VIDEO_SECONDS
                or (mode == 'natural' and container_length > target)
                or abs(Fraction(container_length) - expected) > Fraction(1, 1000)
                or abs(audio_length - expected) > Fraction(1, SAMPLE_RATE)
                or (mode == 'natural' and audio_length > target)
                or audio_length > MAX_VIDEO_SECONDS):
            raise ValueError()
        return {'actual_frames': expected_frames, 'duration': float(expected),
                'container_duration': float(container_length), 'fps': FPS}
    except (KeyError, TypeError, ValueError, StopIteration, ArithmeticError,
            OSError, subprocess.SubprocessError):
        raise OutputTimingError() from None
