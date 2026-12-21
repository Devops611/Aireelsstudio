"""Shared script, pacing and video limits, without rendering or network effects.

An explicit target is an integer number of seconds. The renderer is responsible
for measuring narration and allocating frames according to the selected pacing;
these text estimates never authorize trimming speech or promise a measured fit.
"""
from __future__ import annotations

import math
import re
from decimal import Decimal, ROUND_CEILING

MAX_VIDEO_SECONDS = 240
FPS = 30
MAX_SCRIPT_CHARS = 12_000
MAX_SCENE_CHARS = 300
MAX_SCENES = 40
ESTIMATED_WORDS_PER_MINUTE = 155

_SENTENCE_END = re.compile(r'''[.!?।！？…]["'”’»\)\]]*(?=\s)''')


def validate_target(value, allow_auto=True):
    """Return an integer target or None; reject coercion, booleans and NaN."""
    if value is None and allow_auto:
        return None
    if type(value) is not int or not 1 <= value <= MAX_VIDEO_SECONDS:
        raise ValueError('Target duration must be an integer from 1 to 240 seconds')
    return value


def validate_pacing_mode(value='exact', target_seconds=None):
    """Natural narration is opt-in and always has a selected upper limit."""
    if not isinstance(value, str) or value not in ('exact', 'natural'):
        raise ValueError('Pacing mode must be exact or natural')
    validate_target(target_seconds, allow_auto=value == 'exact')
    return value


def validate_script(text):
    """Validate the complete source before any whitespace normalization."""
    if not isinstance(text, str) or not text.strip() or len(text) > MAX_SCRIPT_CHARS:
        raise ValueError('Script must contain 1–12000 characters, including whitespace')
    if '\x00' in text:
        raise ValueError('Script must not contain null characters')
    return text.strip()


def validate_scenes(scenes):
    """Validate canonical narration strings; no splitting or text truncation."""
    if not isinstance(scenes, list) or not 1 <= len(scenes) <= MAX_SCENES:
        raise ValueError('Use 1–40 narration scenes')
    result = []
    for scene in scenes:
        if (not isinstance(scene, str) or not scene.strip()
                or len(scene) > MAX_SCENE_CHARS or '\x00' in scene):
            raise ValueError('Each narration scene must contain 1–300 characters')
        result.append(scene.strip())
    if sum(len(scene) for scene in result) > MAX_SCRIPT_CHARS:
        raise ValueError('Combined narration exceeds the 12000-character script limit')
    return result


def normalized_text(text):
    """Compare content while permitting only whitespace changes between scenes."""
    return ' '.join(text.split())


def _split_piece(text, prefer_sentences=True):
    result = []
    remaining = text.strip()
    while remaining:
        if len(remaining) <= MAX_SCENE_CHARS:
            result.append(remaining)
            break
        window = remaining[:MAX_SCENE_CHARS + 1]
        boundaries = [match.start() for match in re.finditer(r'\s+', window)
                      if 0 < match.start() <= MAX_SCENE_CHARS]
        if not boundaries:
            raise ValueError('A word or unbroken token exceeds 300 characters; add a word boundary instead of truncating it')
        boundary = boundaries[-1]
        if prefer_sentences:
            # Prefer a complete sentence when doing so leaves a useful scene;
            # very short early sentences do not force dozens of tiny scenes.
            sentence_ends = [match.end() for match in _SENTENCE_END.finditer(window)
                             if MAX_SCENE_CHARS // 2 <= match.end() <= boundary]
            if sentence_ends:
                boundary = sentence_ends[-1]
        result.append(remaining[:boundary].strip())
        remaining = remaining[boundary:].lstrip()
    return result


def split_script(text):
    """Turn one script into bounded scenes without dropping or cutting words.

    Short nonempty lines retain their legacy scene boundaries. Longer input
    prefers paragraph/line and sentence endings, then word boundaries. If those
    natural boundaries need more than 40 scenes, a second greedy word-boundary
    pass uses the available scene space. If it still cannot fit, reject the
    complete script rather than silently discard narration.
    """
    source = validate_script(text)
    lines = [line.strip() for line in source.splitlines() if line.strip()]
    if len(lines) <= MAX_SCENES and all(len(line) <= MAX_SCENE_CHARS for line in lines):
        return validate_scenes(lines)
    scenes = []
    for line in lines:
        scenes.extend(_split_piece(line))
    if len(scenes) > MAX_SCENES:
        scenes = _split_piece(normalized_text(source), prefer_sentences=False)
    if len(scenes) > MAX_SCENES:
        raise ValueError('This script needs more than 40 scenes at 300 characters each; shorten it or use shorter words')
    # This is also an invariant check for future splitter changes. It never
    # silently repairs, summarizes or drops part of the user's source.
    if normalized_text(' '.join(scenes)) != normalized_text(source):
        raise ValueError('Scene preparation could not preserve the complete script')
    return validate_scenes(scenes)


def validate_speed(value):
    if (isinstance(value, bool) or not isinstance(value, (int, float))
            or not -30 <= value <= 30 or not math.isfinite(value) or int(value) != value):
        raise ValueError('Speaking speed must be an integer between -30 and 30')
    return int(value)


def speech_units(text):
    """Word/character heuristic only, useful for planning short narration."""
    return sum(max(1.0, len(word) / 6.0) for word in text.split())


def estimate_speech_seconds(scenes, speed=0):
    """Rough text estimate; actual voice synthesis is the timing authority."""
    speed = validate_speed(speed)
    text = ' '.join(validate_scenes(scenes))
    rate = ESTIMATED_WORDS_PER_MINUTE * (1 + speed / 100) / 60
    pauses = len(re.findall(r'[.!?।！？…]', text)) * 0.16 + len(re.findall(r'[,;:，؛]', text)) * 0.08
    return round(speech_units(text) / rate + pauses, 2)


def fit_report(scenes, scene_minimums, target_seconds=None, pacing_mode='exact', speed=0):
    """Estimate scene fit locally, retaining every word and user minimum.

    This mirrors the renderer's frame/tail allocation using a text heuristic,
    not synthesized speech. A successful estimate is never a fit guarantee.
    Each scene contributes its own larger speech or manual-time requirement.
    """
    scenes = validate_scenes(scenes)
    target = validate_target(target_seconds)
    mode = validate_pacing_mode(pacing_mode, target)
    speed = validate_speed(speed)
    if (not isinstance(scene_minimums, (list, tuple))
            or len(scene_minimums) != len(scenes)):
        raise ValueError('Scene minimums must match the narration scenes')
    for minimum in scene_minimums:
        if (isinstance(minimum, bool) or not isinstance(minimum, (int, float))
                or not 0 <= minimum <= MAX_VIDEO_SECONDS or not math.isfinite(minimum)):
            raise ValueError('Scene minimums must be finite numbers from 0 to 240 seconds')
    tail = Decimal('0.1' if mode == 'exact' and target is not None else '0.55')
    speech = [estimate_speech_seconds([text], speed) for text in scenes]
    required_frames = [int((max(Decimal(str(seconds)) + tail, Decimal(str(minimum)))
                            * FPS).to_integral_value(rounding=ROUND_CEILING))
                       for seconds, minimum in zip(speech, scene_minimums)]
    # Natural mode promises at least one second, without changing a scene's
    # speech or configured minimum. Legacy automatic timing has no new floor.
    if mode == 'natural' and sum(required_frames) < FPS:
        required_frames[-1] += FPS - sum(required_frames)
    total_required = sum(required_frames)
    budget_frames = (target if target is not None else MAX_VIDEO_SECONDS) * FPS
    overflow = total_required > budget_frames
    output_frames = None if overflow else list(required_frames)
    if not overflow and mode == 'exact' and target is not None:
        # Integer hundredths are the heuristic's precision. Largest remainder
        # gives a stable proportional split and preserves every selected frame.
        weights = [max(1, round(value * 100)) for value in speech]
        total_weight = sum(weights)
        spare = budget_frames - total_required
        shares = [(spare * weight) // total_weight for weight in weights]
        rest = spare - sum(shares)
        order = sorted(range(len(weights)),
                       key=lambda index: (-(spare * weights[index] % total_weight), index))
        for index in order[:rest]:
            shares[index] += 1
        output_frames = [required + extra for required, extra in zip(required_frames, shares)]
    total_speech = round(math.fsum(speech), 6)
    total_output = None if overflow else sum(output_frames) / FPS
    total_hold = None if overflow else total_output - total_speech
    # Compare the strict 25% boundary as a rational expression. Binary float
    # subtraction must not classify an exactly-25% hold as substantial.
    substantial = (not overflow and
                   4 * sum(round(value * 100) for value in speech) * FPS < 3 * sum(output_frames) * 100)
    status = 'likely_overflow' if overflow else 'substantial_holds' if substantial else 'within_estimate'
    rows = []
    for index, (seconds, minimum, required) in enumerate(zip(speech, scene_minimums, required_frames)):
        output = None if overflow else output_frames[index] / FPS
        rows.append({'scene': index + 1, 'estimated_speech_seconds': seconds,
                     'minimum_seconds': minimum,
                     'estimated_required_seconds': round(required / FPS, 6),
                     'estimated_output_seconds': None if overflow else round(output, 6),
                     'estimated_added_hold_seconds': None if overflow else round(output - seconds, 6)})
    suggested = max(1, (total_required + FPS - 1) // FPS)
    return {'basis': 'heuristic', 'pacing_mode': mode, 'target_seconds': target,
            'estimated_speech_seconds': total_speech,
            'estimated_required_seconds': round(total_required / FPS, 6),
            'estimated_output_seconds': None if overflow else round(total_output, 6),
            'estimated_added_hold_seconds': None if overflow else round(total_hold, 6),
            'suggested_target_seconds': suggested if suggested <= MAX_VIDEO_SECONDS else None,
            'status': status, 'scenes': rows}
