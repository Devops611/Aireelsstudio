"""Narration and captions with explicit timing provenance.

The synthesized audio remains the timing authority. Provider word boundaries
can drive word highlighting; a character-count estimate cannot. ASS highlights
use absolute events, so a pause never shifts the following word earlier.
"""
from __future__ import annotations

import asyncio
import math
import os
import re
import shutil
import subprocess
import threading
import unicodedata
from pathlib import Path

TIMING_SOURCES = frozenset(('edge_word_boundary', 'whisper_transcription',
                            'estimated_duration', 'provided_timestamps'))
_ESTIMATED_WARNING = ('Caption timing is estimated from text length, not measured '
                      'word boundaries. Review the phrase timing.')
_TRANSCRIPTION_WARNING = ('Whisper supplies transcription timestamps, not forced '
                          'alignment of the original script. Review the timing.')
_ASS_WHITE = r'{\1c&HFFFFFF&}'
_ASS_HIGHLIGHT = r'{\1c&H00E8FF&}'
_CAPTION_WIDTH = 880
_CAPTION_HEIGHT = 280


class WordTimings(list):
    """Backward-compatible cue list carrying the source of its timestamps.

    Cues are ``(start_seconds, end_seconds, original_word)`` tuples. Callers
    using the historic plain list API are treated as providing word timestamps.
    ``duration_seconds`` bounds the cues; ``original_text`` protects wording.
    """
    def __init__(self, values=(), *, source='provided_timestamps', precision='word',
                 warnings=(), duration_seconds=None, original_text=None):
        if source not in TIMING_SOURCES or precision not in ('word', 'estimated'):
            raise ValueError('Invalid caption timing provenance')
        if source == 'estimated_duration' and precision != 'estimated':
            raise ValueError('Estimated caption timing cannot claim word precision')
        super().__init__(values)
        self.source = source
        self.precision = precision
        self.warnings = list(warnings)
        self.duration_seconds = duration_seconds
        self.original_text = original_text


def _finite_number(value):
    return (not isinstance(value, bool) and isinstance(value, (int, float))
            and math.isfinite(value))


def validate_word_timings(words, duration_seconds=None):
    """Validate every cue; never sort, discard, or silently truncate words.

    One millisecond of duration-rounding tolerance is allowed only at the audio
    endpoint. Such an endpoint is clamped to the supplied measured duration.
    Gaps are valid; overlapping or reversed word intervals are not.
    """
    if (duration_seconds is not None and
            (not _finite_number(duration_seconds) or duration_seconds <= 0)):
        raise ValueError('Caption audio duration must be positive and finite')
    if not isinstance(words, (list, tuple)) or not words:
        raise ValueError('Captions require nonempty timed words')
    result = []
    previous_end = 0.0
    for cue in words:
        if not isinstance(cue, (list, tuple)) or len(cue) != 3:
            raise ValueError('Each caption cue needs start, end and text')
        start, end, text = cue
        if (not _finite_number(start) or not _finite_number(end)
                or start < 0 or end <= start or start < previous_end - 1e-9
                or not isinstance(text, str) or not text.strip() or '\x00' in text):
            raise ValueError('Caption cues must be finite, ordered, nonoverlapping and nonempty')
        if duration_seconds is not None:
            if end > duration_seconds + 0.001:
                raise ValueError('Caption cue extends beyond the narration audio')
            end = min(end, duration_seconds)
            if end <= start:
                raise ValueError('Caption cue has no duration inside the narration audio')
        result.append((float(start), float(end), ' '.join(text.split())))
        previous_end = end
    return result


def _word_key(text):
    """Allow case/outer punctuation differences without accepting changed words."""
    text = unicodedata.normalize('NFKC', text).casefold().replace('’', "'")
    while text and unicodedata.category(text[0]).startswith('P'):
        text = text[1:]
    while text and unicodedata.category(text[-1]).startswith('P'):
        text = text[:-1]
    return text


def estimated_word_timings(text, length, warnings=()):
    """Estimate times while retaining every original word and its punctuation."""
    if (not isinstance(text, str) or not text.strip() or '\x00' in text
            or not _finite_number(length) or length <= 0):
        raise ValueError('Caption estimates need nonempty text and positive audio duration')
    tokens = text.split()
    weights = [max(1, len(token)) for token in tokens]
    total = sum(weights)
    position, consumed, cues = 0.0, 0, []
    for token, weight in zip(tokens, weights):
        consumed += weight
        end = length * consumed / total
        cues.append((position, end, token))
        position = end
    return WordTimings(cues, source='estimated_duration', precision='estimated',
                       warnings=[*warnings, _ESTIMATED_WARNING],
                       duration_seconds=float(length), original_text=text)


def source_word_timings(text, length, words, source):
    """Accept provider timings only when they cover the original script.

    Recognition is never allowed to rewrite captions. A mismatch, missing word
    or invalid timestamp produces an explicit estimated fallback with the
    complete source text. Matching cues use the source's punctuation and case.
    """
    if source not in ('edge_word_boundary', 'whisper_transcription', 'provided_timestamps'):
        raise ValueError('Unknown word timing source')
    notes = [_TRANSCRIPTION_WARNING] if source == 'whisper_transcription' else []
    try:
        checked = validate_word_timings(words, length)
    except ValueError:
        return estimated_word_timings(text, length, [*notes,
            'Word timestamps were missing or invalid; the complete original '
            'script was retained with estimated timing.'])
    tokens = text.split()
    if (len(tokens) != len(checked)
            or any(not _word_key(original) or _word_key(original) != _word_key(cue[2])
                   for original, cue in zip(tokens, checked))):
        return estimated_word_timings(text, length, [*notes,
            'Caption words did not match the script; the original wording was '
            'retained with estimated timing.'])
    return WordTimings([(start, end, token) for (start, end, _), token in zip(checked, tokens)],
                       source=source, precision='word', warnings=notes,
                       duration_seconds=float(length), original_text=text)


NEURAL_VOICES = {
    'en-US-JennyNeural': ('en', 'female', 'Jenny — Clear US female'),
    'en-US-AriaNeural': ('en', 'female', 'Aria — Expressive US storyteller'),
    'en-US-EmmaNeural': ('en', 'female', 'Emma — Warm conversational US female'),
    'en-US-GuyNeural': ('en', 'male', 'Guy — Crisp US narrator'),
    'en-US-AndrewNeural': ('en', 'male', 'Andrew — Deep cinematic US male'),
    'en-GB-SoniaNeural': ('en', 'female', 'Sonia — British documentary female'),
    'bn-BD-NabanitaNeural': ('bn', 'female', 'Nabanita — Natural Bangladesh female'),
    'bn-BD-PradeepNeural': ('bn', 'male', 'Pradeep — Natural Bangladesh male'),
    'bn-IN-TanishaaNeural': ('bn', 'female', 'Tanishaa — Expressive Bengali female'),
    'bn-IN-BashkarNeural': ('bn', 'male', 'Bashkar — Warm Bengali male'),
}


def resolve_edge_voice(lang, gender, requested=None):
    if isinstance(requested, str) and requested in NEURAL_VOICES:
        return requested
    return {('en', 'female'): 'en-US-JennyNeural', ('en', 'male'): 'en-US-GuyNeural',
            ('bn', 'female'): 'bn-BD-NabanitaNeural', ('bn', 'male'): 'bn-BD-PradeepNeural'}[lang, gender]


_WHISPER_LOCK = threading.Lock()
_WHISPER_CACHE = {}
_WHISPER_MODELS = frozenset(('tiny', 'base', 'small'))


def _get_whisper_model(whisper_model_cls):
    model_size = (os.getenv('WHISPER_MODEL') or 'base').strip().lower() or 'base'
    if model_size not in _WHISPER_MODELS:
        model_size = 'base'
    compute_type = 'int8'
    cpu_threads = max(1, min(2, os.cpu_count() or 2))
    key = (whisper_model_cls, model_size, compute_type, cpu_threads)
    with _WHISPER_LOCK:
        model = _WHISPER_CACHE.get(key)
        if model is None:
            model = whisper_model_cls(
                model_size,
                device='cpu',
                compute_type=compute_type,
                cpu_threads=cpu_threads,
                num_workers=1,
            )
            _WHISPER_CACHE[key] = model
        return model


def synthesize(text, wav, p, duration):
    lang = p.get('language', 'en')
    speed = p.get('speed', 0)
    provider = p.get('voice_provider', 'offline')
    gender = p.get('voice_gender', 'female')
    words = []
    source = 'estimated_duration'
    if provider == 'edge':
        import edge_tts
        voice = resolve_edge_voice(lang, gender, p.get('voice_name') or p.get('voice'))
        mp3 = wav.with_suffix('.mp3')

        async def go():
            for attempt in range(3):
                words.clear()
                try:
                    with mp3.open('wb') as audio:
                        async for chunk in edge_tts.Communicate(
                                text, voice, rate=f'{speed:+d}%', boundary='WordBoundary').stream():
                            if chunk['type'] == 'audio':
                                audio.write(chunk['data'])
                            elif chunk['type'] == 'WordBoundary':
                                words.append((chunk['offset'] / 1e7,
                                              (chunk['offset'] + chunk['duration']) / 1e7,
                                              chunk['text']))
                    if not mp3.is_file() or mp3.stat().st_size == 0:
                        raise RuntimeError('Edge TTS produced an empty audio file')
                    return
                except Exception:
                    if attempt >= 2:
                        raise
                    await asyncio.sleep(0.5 * (attempt + 1))

        asyncio.run(go())
        if not mp3.is_file() or mp3.stat().st_size == 0:
            raise RuntimeError('Edge TTS produced an empty audio file')
        subprocess.run(
            ['ffmpeg', '-nostdin', '-y', '-v', 'error', '-threads', '1', '-i', str(mp3), str(wav)],
            check=True,
        )
        source = 'edge_word_boundary'
    else:
        speech = shutil.which('espeak') or shutil.which('espeak-ng')
        if speech:
            subprocess.run([speech, '-v', lang + ('+f3' if gender == 'female' else '+m3'),
                            '-s', str(round(155 * (1 + speed / 100))), '-w', str(wav), '--', text], check=True)
        elif lang == 'en':
            narration = wav.with_suffix('.speech.txt')
            narration.write_text(text, encoding='utf-8')
            subprocess.run(['ffmpeg', '-nostdin', '-y', '-v', 'error', '-f', 'lavfi', '-i',
                            'flite=textfile=' + narration.name + ':voice=' + ('slt' if gender == 'female' else 'rms'),
                            '-af', 'atempo=' + str(1 + speed / 100), str(wav)], cwd=wav.parent, check=True)
        else:
            raise RuntimeError('Install eSpeak or eSpeak NG for offline Bengali narration')
    length = duration(wav)
    if p.get('alignment') == 'whisper':
        from faster_whisper import WhisperModel
        model = _get_whisper_model(WhisperModel)
        if wav.is_file():
            import numpy as np
            raw = subprocess.check_output([
                'ffmpeg', '-nostdin', '-v', 'error', '-threads', '1',
                '-i', str(wav), '-ar', '16000', '-ac', '1',
                '-f', 'f32le', '-c:a', 'pcm_f32le', 'pipe:1',
            ])
            audio_input = np.frombuffer(raw, dtype='<f4').copy()
        else:
            audio_input = str(wav)
        segments, _ = model.transcribe(audio_input, language=lang, word_timestamps=True)
        words = [(word.start, word.end, word.word.strip())
                 for segment in segments for word in (segment.words or [])]
        source = 'whisper_transcription'
    if source == 'estimated_duration':
        return length, estimated_word_timings(text, length)
    return length, source_word_timings(text, length, words, source)


def stamp(t, ass=False):
    scale = 100 if ass else 1000
    n = round(t * scale)
    hours, n = divmod(n, 3600 * scale)
    minutes, n = divmod(n, 60 * scale)
    seconds, fraction = divmod(n, scale)
    return (f'{hours}:{minutes:02}:{seconds:02}.{fraction:02}' if ass else
            f'{hours:02}:{minutes:02}:{seconds:02},{fraction:03}')


def _clusters(text):
    """Keep combining marks, Bengali conjuncts and joined sequences intact."""
    result = []
    for char in text:
        if result and (unicodedata.category(char).startswith('M') or char == '\u200d'
                       or result[-1].endswith('\u200d')
                       or unicodedata.combining(result[-1][-1]) == 9):
            result[-1] += char
        else:
            result.append(char)
    return result


def _units(text):
    result = 0.0
    for char in text:
        category = unicodedata.category(char)
        if category == 'Cf':
            continue
        if char.isspace() or category.startswith('M'):
            result += 0.4
        elif char in 'MWmw@%&':
            result += 1.1
        elif 'A' <= char <= 'Z':
            result += 0.9
        elif 'a' <= char <= 'z':
            result += 0.7
        elif ord(char) < 128:
            result += 0.9
        else:
            result += 1.2
    return result


def _wrap(group, size):
    """Return lines of (cue-index, text) without dropping any glyphs."""
    limit = _CAPTION_WIDTH / size
    lines, line, width = [], [], 0.0
    for index, (_, _, text) in enumerate(group):
        for token in text.split():
            units = _units(token)
            space = 0.4 if line else 0.0
            if width + space + units <= limit:
                line.append((index, token))
                width += space + units
                continue
            if line:
                lines.append(line)
                line, width = [], 0.0
            if units <= limit:
                line, width = [(index, token)], units
                continue
            part = ''
            for cluster in _clusters(token):
                if part and _units(part + cluster) > limit:
                    lines.append([(index, part)])
                    part = ''
                part += cluster
            if part:
                line, width = [(index, part)], _units(part)
    if line:
        lines.append(line)
    return lines


def _groups(words):
    groups, group = [], []
    for word in words:
        # A long pause or a sentence ending is an editorial phrase boundary.
        if group and (len(group) >= 6 or word[0] - group[-1][1] >= 0.75
                      or re.search(r'[.!?।！？…][\"\'”’\)\]]*$', group[-1][2])
                      or len(_wrap(group + [word], 56)) > 2):
            groups.append(group)
            group = []
        group.append(word)
    if group:
        groups.append(group)
    # Do not leave a single trailing word on screen merely because a previous
    # phrase hit the six-word limit. Balance adjacent chunks of the same
    # sentence, while preserving genuine sentence/pause boundaries and width.
    for index in range(1, len(groups)):
        previous, current = groups[index - 1], groups[index]
        if (len(current) >= 3 or len(previous) < 4
                or current[0][0] - previous[-1][1] >= .75
                or re.search(r'[.!?।！？…][\"\'”’\)\]]*$', previous[-1][2])):
            continue
        joined = previous + current
        choices = [cut for cut in range(3, len(joined) - 1)
                   if cut <= 6 and 2 <= len(joined) - cut <= 6
                   and len(_wrap(joined[:cut], 56)) <= 2
                   and len(_wrap(joined[cut:], 56)) <= 2]
        if choices:
            cut = min(choices, key=lambda value: (abs(len(joined) - 2 * value), -value))
            groups[index - 1], groups[index] = joined[:cut], joined[cut:]
    return groups


def _layout(group):
    for size in range(56, 27, -2):
        lines = _wrap(group, size)
        if (len(lines) <= 2 or size == 28) and len(lines) * math.ceil(size * 1.65) <= _CAPTION_HEIGHT:
            return lines, size
    raise ValueError('Caption text cannot fit safely; split the long unbroken word or turn off burned captions')


def _ass_escape(text):
    # A WORD JOINER after a literal backslash prevents \N/\h interpretation
    # without removing the original visible character. libass treats escaped
    # braces as literal braces, so user text can never inject override tags.
    return text.replace('\\', '\\\u2060').replace('{', r'\{').replace('}', r'\}')


def _ass_text(lines, size, active=None):
    body = []
    for line in lines:
        parts = []
        for index, text in line:
            parts.append((_ASS_HIGHLIGHT if index == active else _ASS_WHITE) + _ass_escape(text))
        body.append(' '.join(parts))
    return r'{\q2\fs' + str(size) + '}' + r'\N'.join(body)


def captions(path, words, lang, mode):
    """Write ASS and return the actual phrase schedule for preview/SRT/QA.

    ``off`` still returns every phrase for downloadable subtitles. Its ASS file
    has no dialogue events. Estimated timestamps always fall back from karaoke
    to plain phrases; source word timestamps use absolute highlight intervals.
    """
    if lang not in ('en', 'bn') or mode not in ('karaoke', 'plain', 'off'):
        raise ValueError('Invalid caption language or mode')
    source = getattr(words, 'source', 'provided_timestamps')
    precision = getattr(words, 'precision', 'word')
    notes = list(getattr(words, 'warnings', []))
    original = getattr(words, 'original_text', None)
    checked = validate_word_timings(words, getattr(words, 'duration_seconds', None))
    if original is not None and ' '.join(word[2] for word in checked) != ' '.join(original.split()):
        raise ValueError('Caption cues do not preserve the complete original script')
    effective = mode
    if mode == 'karaoke' and precision != 'word':
        effective = 'plain'
        notes.append('Karaoke was changed to plain phrase captions because exact word timing is unavailable.')
    font = 'Noto Sans Bengali' if lang == 'bn' else 'DejaVu Sans'
    header = f'''[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 2
[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,{font},56,&H00FFFFFF,&H00FFFFFF,&H00101010,&H80000000,-1,0,0,0,100,100,0,0,1,3,1,2,100,100,270,1
[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
'''
    events, segments = [], []

    def event(start, end, text):
        # ASS is centisecond based. Round absolute timestamps once instead of
        # summing rounded word durations, so rounding cannot accumulate drift.
        if round(end * 100) > round(start * 100):
            events.append(f'Dialogue: 0,{stamp(start, True)},{stamp(end, True)},Default,,0,0,0,,{text}')

    for group in _groups(checked):
        start, end = group[0][0], group[-1][1]
        segments.append({'start': start, 'end': end, 'text': ' '.join(word[2] for word in group)})
        if effective == 'off':
            continue
        wrapped, size = _layout(group)
        if size < 44:
            notes.append('Long caption text was scaled down to keep every word inside the subtitle area.')
        if effective == 'plain':
            event(start, end, _ass_text(wrapped, size))
            continue
        cursor = start
        for index, (begin, finish, _) in enumerate(group):
            if begin > cursor:
                event(cursor, begin, _ass_text(wrapped, size))
            event(begin, finish, _ass_text(wrapped, size, index))
            cursor = finish
    path.write_text(header + '\n'.join(events) + '\n', encoding='utf-8')
    return {'requested_mode': mode, 'effective_mode': effective,
            'timing_source': source, 'precision': precision,
            'warnings': list(dict.fromkeys(notes)), 'segments': segments}
