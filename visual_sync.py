"""Inspectable presentation receipts, never a semantic-match score.

The renderer shares one frame clock with narration, captions and illustration.
This module verifies those relationships at the queue boundary. A structurally
valid report still needs editorial review: keyword selection and ASR are not a
proof that an illustration is appropriate or every spoken word is aligned.
"""
from __future__ import annotations

import json
import math

from duration_policy import FPS, normalized_text
from timeline import VISUAL_KINDS
from style_catalog import scene_reference

SCHEMA = 'ai-reels-studio.visual-sync.v1'
SOURCES = ('storyboard', 'keyword', 'fallback', 'legacy3d', 'library')
TIMING_SOURCES = ('edge_word_boundary', 'whisper_transcription',
                  'estimated_duration', 'provided_timestamps')


def scene_record(visual, caption, start_frame, frames, speech_samples):
    offset = start_frame / FPS
    return {
        'scene': 0,  # Assigned in the complete ordered report.
        'start_frame': start_frame, 'end_frame': start_frame + frames,
        'narration_start_frame': start_frame,
        'narration_end_frame': start_frame + math.ceil(speech_samples / 1600),
        'kind': visual['kind'], 'headline': visual['headline'],
        'source': visual['source'], 'needs_review': bool(visual['needs_review']),
        'caption_mode': caption['effective_mode'],
        'timing_source': caption['timing_source'],
        'timing_precision': caption['precision'],
        'caption_segments': [
            {'start': round(item['start'] + offset, 6),
             'end': round(item['end'] + offset, 6), 'text': item['text']}
            for item in caption['segments']],
    }


def build_report(project, records, caption_warnings=()):
    warnings = list(dict.fromkeys(caption_warnings))
    hold_ratio = project['added_hold_seconds'] / project['duration']
    if hold_ratio > .25:
        warnings.append('More than 25% of this video is added hold time. Review scene minimums or choose Natural narration for a shorter result.')
    if any(row['needs_review'] for row in records):
        warnings.append('Automatic or abstract visuals need editorial review. Keyword selection does not verify semantic accuracy.')
    if any(row['timing_precision'] == 'estimated' for row in records):
        warnings.append('Some phrase times are estimated from narration duration. This render does not claim exact word alignment for those scenes.')
    if any('style_reference' in row for row in records):
        warnings.append('Selected style recipes are creative references. Palette mode applies only background and accent colors; recipe geometry, materials, lighting and motion are not rendered.')
    if any('media_source' in row for row in records):
        warnings.append('Imported visuals require editorial review; no semantic-match claim is made. Source audio is muted. Short clips freeze their last frame; palette colors affect only overlays and letterboxing.')
    for index, row in enumerate(records):
        row['scene'] = index + 1
    report = {'schema': SCHEMA, 'fps': FPS, 'scene_count': len(records),
              'hold_ratio': round(hold_ratio, 6), 'warnings': warnings,
              'scenes': records}
    validate_report(report, project)
    return report


def _number(value, low, high):
    return (type(value) in (int, float) and math.isfinite(value)
            and low <= value <= high)


def _text(value, maximum):
    return (isinstance(value, str) and len(value) <= maximum
            and not any(ord(char) < 32 or ord(char) == 127 for char in value))


def validate_report(report, project):
    """Reject invalid frame, caption, wording or provenance data before publish."""
    def fail():
        raise ValueError('Visual synchronization report does not match the rendered narration')

    texts = project.get('scenes', [])
    storyboard = project.get('storyboard', [])
    durations = project.get('actual_durations', [])
    measured = project.get('scene_timing', [])
    if (not isinstance(report, dict) or report.get('schema') != SCHEMA
            or report.get('fps') != FPS or type(report.get('fps')) is not int
            or type(report.get('scene_count')) is not int
            or report.get('scene_count') != len(texts)
            or not isinstance(report.get('scenes'), list)
            or len(report['scenes']) != len(texts)
            or len(durations) != len(texts) or len(measured) != len(texts)
            or not _number(report.get('hold_ratio'), 0, 1)
            or not isinstance(report.get('warnings'), list)
            or len(report['warnings']) > 30
            or any(not _text(item, 600) for item in report['warnings'])):
        fail()
    expected_ratio = project.get('added_hold_seconds', 0) / project['duration']
    if abs(report['hold_ratio'] - expected_ratio) > .000002:
        fail()
    cursor = 0
    for index, (row, text, seconds, timing) in enumerate(zip(report['scenes'], texts, durations, measured)):
        frames = round(seconds * FPS)
        expected_end = cursor + math.ceil(timing['narration_seconds'] * FPS - .00002)
        if (not isinstance(row, dict) or type(row.get('scene')) is not int
                or row['scene'] != index + 1
                or any(type(row.get(key)) is not int for key in
                       ('start_frame', 'end_frame', 'narration_start_frame', 'narration_end_frame'))
                or row['start_frame'] != cursor or row['end_frame'] != cursor + frames
                or row['narration_start_frame'] != cursor
                or row['narration_end_frame'] != expected_end
                or row['narration_end_frame'] > row['end_frame']
                or row.get('kind') not in (*VISUAL_KINDS[1:], 'cube3d', 'torus3d', 'imported_media')
                or not _text(row.get('headline'), 72)
                or not row['headline'].strip()
                or row.get('source') not in SOURCES
                or type(row.get('needs_review')) is not bool
                or (row['source'] != 'storyboard' and not row['needs_review'])
                or row.get('caption_mode') not in ('plain', 'karaoke', 'off')
                or row.get('timing_source') not in TIMING_SOURCES
                or row.get('timing_precision') not in ('word', 'estimated')
                or (row['timing_source'] == 'estimated_duration') != (row['timing_precision'] == 'estimated')
                or (row['timing_precision'] == 'estimated' and row['caption_mode'] == 'karaoke')):
            fail()
        from visual_composer import resolve_visual
        expected_visual = resolve_visual(text, storyboard[index] if index < len(storyboard) else {},
                                         project.get('language', 'en'))
        if any(row[key] != expected_visual[key] for key in ('kind', 'headline', 'source', 'needs_review')):
            fail()
        scene = storyboard[index] if index < len(storyboard) else {}
        if 'media_asset_id' in scene:
            from studio_media import receipt
            try:
                actual_media = json.dumps(row.get('media_source'), sort_keys=True, allow_nan=False)
                expected_media = json.dumps(receipt(project, scene, frames), sort_keys=True, allow_nan=False)
            except (TypeError, ValueError, KeyError):
                fail()
            if actual_media != expected_media:
                fail()
        elif 'media_source' in row:
            fail()
        if 'style_recipe_id' in scene or 'style_recipe_mode' in scene:
            from projects import STYLES
            base_bg, base_fg = STYLES[project.get('style', 'cinematic')]
            palette = project.get('reference_style') or {}
            expected_style = scene_reference(scene, palette.get('background', base_bg),
                                             palette.get('foreground', base_fg))
            try:
                # JSON equality is type-sensitive (False is not 0), and also
                # rejects added worker claims such as generated native geometry.
                actual = json.dumps(row.get('style_reference'), sort_keys=True, allow_nan=False)
                expected = json.dumps(expected_style, sort_keys=True, allow_nan=False)
            except (TypeError, ValueError):
                fail()
            if actual != expected:
                fail()
        elif 'style_reference' in row:
            fail()
        segments = row.get('caption_segments')
        if not isinstance(segments, list) or not 1 <= len(segments) <= 300:
            fail()
        previous = cursor / FPS
        caption_text = []
        audio_end = cursor / FPS + timing['narration_seconds']
        for segment in segments:
            if (not isinstance(segment, dict)
                    or not _number(segment.get('start'), previous - .000002, audio_end + .002)
                    or not _number(segment.get('end'), segment['start'], audio_end + .002)
                    or segment['end'] <= segment['start']
                    or not _text(segment.get('text'), 600) or not segment['text'].strip()):
                fail()
            previous = segment['end']
            caption_text.append(segment['text'])
        if normalized_text(' '.join(caption_text)) != normalized_text(text):
            fail()
        cursor += frames
    if cursor != project.get('actual_frames'):
        fail()
    return report
