"""Portrait rendering with measured narration and a frame-accurate duration budget."""
from voice import synthesize, captions, stamp
import subprocess as sp
import math
import os
import unicodedata
import wave
from pathlib import Path

import numpy as np

from duration_policy import FPS, MAX_SCENES, validate_pacing_mode, validate_target
from duration_render import (SAMPLE_RATE, allocate_frames, assemble_narration,
                             pcm_samples, verify_output)
from visual_composer import resolve_visual, render_scene_base
from visual_sync import build_report, scene_record
from style_catalog import scene_reference
import studio_media


# Leave a separate lower region for the rule and subtitles. Even the opening
# 1.12x whole-frame zoom keeps this body above y=1400 and inside the frame edges.
SCENE_TEXT_BOX = (100, 330, 880, 1020)


def _text_units(text):
    """Conservative font-em widths for the deployed DejaVu/Bengali fonts."""
    result = 0.0
    for char in text:
        category = unicodedata.category(char)
        if category == 'Cf':
            continue
        if char.isspace():
            result += 0.4
        elif category.startswith('M'):
            result += 0.4
        elif char in 'MWmw@%&':
            result += 1.1
        elif 'A' <= char <= 'Z':
            result += 0.9
        elif 'a' <= char <= 'z':
            result += 0.7
        elif '0' <= char <= '9':
            result += 0.72
        elif ord(char) < 128:
            result += 0.9
        else:
            # Wide Unicode glyphs, fallback glyphs and Bengali consonants get
            # more space than an em; never treat a character as a narrow letter.
            result += 1.2
    return result


def _text_clusters(word):
    """Keep combining marks, virama conjuncts and ZWJ sequences together."""
    clusters = []
    for char in word:
        if clusters and (unicodedata.category(char).startswith('M') or char == '\u200d'
                         or clusters[-1].endswith('\u200d')
                         or unicodedata.combining(clusters[-1][-1]) == 9):
            clusters[-1] += char
        else:
            clusters.append(char)
    return clusters


def _wrap_scene_text(text, units):
    lines, line = [], ''
    for word in text.split():
        candidate = line + ' ' + word if line else word
        if _text_units(candidate) <= units:
            line = candidate
            continue
        if line:
            lines.append(line)
            line = ''
        for cluster in _text_clusters(word):
            if line and _text_units(line + cluster) > units:
                lines.append(line)
                line = ''
            line += cluster
    if line:
        lines.append(line)
    return lines


def scene_text_layout(text):
    """Fit complete scene text above subtitles, including long unbroken words."""
    _, _, width, height = SCENE_TEXT_BOX
    for size in range(64, 27, -2):
        spacing = max(6, round(size * 0.22))
        lines = _wrap_scene_text(text, width / size)
        estimated_width = max((_text_units(line) * size for line in lines), default=0)
        estimated_height = len(lines) * math.ceil(size * 1.75) + max(0, len(lines) - 1) * spacing
        if lines and estimated_width <= width and estimated_height <= height:
            return {'text': '\n'.join(lines), 'font_size': size, 'line_spacing': spacing,
                    'estimated_width': estimated_width, 'estimated_height': estimated_height}
    raise ValueError('Scene text cannot fit above the captions; split it into shorter scenes')


def headline_layout(text):
    """A short headline has its own area; captions carry the full narration."""
    for size in range(80, 33, -2):
        lines = _wrap_scene_text(text, 880 / size)
        height = len(lines) * math.ceil(size * 1.7) + max(0, len(lines) - 1) * 12
        if lines and height <= 280:
            return {'text': '\n'.join(lines), 'font_size': size, 'line_spacing': 12}
    raise ValueError('Use a shorter scene headline')


def narration_envelope(path, frame_count):
    """One actual PCM RMS measurement per video frame; padded holds are zero."""
    envelope = []
    with wave.open(str(path), 'rb') as audio:
        if audio.getframerate() != SAMPLE_RATE or audio.getsampwidth() != 2:
            raise ValueError('Audio-reactive graphics require measured 48 kHz PCM')
        for _ in range(frame_count):
            raw = audio.readframes(SAMPLE_RATE // FPS)
            values = np.frombuffer(raw, dtype='<i2').astype(np.float32)
            envelope.append(float(np.sqrt(np.mean(values * values))) / 32768 if values.size else 0.)
    ceiling = max(max(envelope, default=0), .01)
    return [min(1., level / ceiling) for level in envelope]


def headline_color(background):
    def luminance(color):
        channels = [int(color[j:j+2], 16) / 255 for j in (0, 2, 4)]
        linear = [v / 12.92 if v <= .04045 else ((v + .055) / 1.055) ** 2.4
                  for v in channels]
        return sum(v * weight for v, weight in zip(linear, (.2126, .7152, .0722)))
    bg = luminance(background)
    def contrast(color):
        ink = luminance(color)
        return (max(bg, ink) + .05) / (min(bg, ink) + .05)
    return max(('182335', 'F7F8FC'), key=contrast)


_EN_FONT_CANDIDATES = (
    '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf',
    '/usr/share/fonts/dejavu-sans-fonts/DejaVuSans.ttf',
    '/usr/share/fonts/TTF/DejaVuSans.ttf',
    'C:/Windows/Fonts/arial.ttf',
)

_BN_FONT_CANDIDATES = (
    '/usr/share/fonts/truetype/noto/NotoSansBengali-Regular.ttf',
    '/usr/share/fonts/google-noto/NotoSansBengali-Regular.ttf',
    '/usr/share/fonts/google-noto-sans-bengali/NotoSansBengali-Regular.ttf',
    '/usr/share/fonts/noto/NotoSansBengali-Regular.ttf',
    'C:/Windows/Fonts/Nirmala.ttf',
    'C:/Windows/Fonts/Vrinda.ttf',
)


def _escape_ffmpeg_filter_path(path):
    """Escape backslashes and colons for FFmpeg filtergraph option values."""
    return str(path).replace('\\', '\\\\').replace(':', '\\:')


def _resolve_font_arg(language):
    """Return a drawtext fontfile=<escaped> or fallback font='...' argument."""
    is_bn = language == 'bn'
    candidates = _BN_FONT_CANDIDATES if is_bn else _EN_FONT_CANDIDATES
    for candidate in candidates:
        if Path(candidate).is_file():
            return f"fontfile={_escape_ffmpeg_filter_path(candidate)}"
    return "font='Noto Sans Bengali'" if is_bn else "font='DejaVu Sans'"


def run(args, cwd):
    result = sp.run(args, cwd=cwd, capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError(result.stderr[-1500:])


def duration(path):
    return float(sp.check_output(['ffprobe', '-v', 'error', '-show_entries',
                                  'format=duration', '-of', 'csv=p=0', str(path)]))


ASPECT_RATIOS = {
    '9:16': (1080, 1920),
    '16:9': (1920, 1080),
    '21:9': (1920, 820),
    '1:1': (1080, 1080),
    '4:5': (1080, 1350),
}

_MUSIC_MOODS = {
    'cinematic': {
        'chords': (
            (110.0, 130.81, 164.81, 220.0),   # Am
            (87.31, 130.81, 174.61, 220.0),   # F
            (130.81, 164.81, 196.0, 261.63),  # C
            (98.0, 146.83, 196.0, 246.94),    # G
        ),
        'bass_hz': (55.0, 43.65, 65.41, 49.0),
        'chord_len': 4.0,
        'pulse_hz': 1.0,
        'gain': 0.115,
    },
    'epic': {
        'chords': (
            (73.42, 110.0, 146.83, 220.0),    # Dm5
            (116.54, 146.83, 174.61, 233.08), # Bb
            (87.31, 130.81, 174.61, 220.0),   # F
            (110.0, 130.81, 164.81, 220.0),   # Am
        ),
        'bass_hz': (36.71, 58.27, 43.65, 55.0),
        'chord_len': 3.2,
        'pulse_hz': 2.0,
        'gain': 0.135,
    },
    'upbeat': {
        'chords': (
            (130.81, 164.81, 196.0, 261.63),  # C
            (110.0, 130.81, 164.81, 220.0),   # Am
            (87.31, 130.81, 174.61, 220.0),   # F
            (98.0, 146.83, 196.0, 246.94),    # G
        ),
        'bass_hz': (65.41, 55.0, 43.65, 49.0),
        'chord_len': 2.5,
        'pulse_hz': 3.0,
        'gain': 0.105,
    },
    'lofi': {
        'chords': (
            (146.83, 174.61, 220.0, 261.63),  # Dm7
            (130.81, 164.81, 196.0, 246.94),  # Cmaj7
            (110.0, 130.81, 164.81, 196.0),   # Am7
            (87.31, 130.81, 174.61, 220.0),   # Fmaj7
        ),
        'bass_hz': (73.42, 65.41, 55.0, 43.65),
        'chord_len': 4.5,
        'pulse_hz': 0.85,
        'gain': 0.095,
    },
    'corporate': {
        'chords': (
            (196.0, 246.94, 293.66, 392.0),   # G
            (146.83, 185.0, 220.0, 293.66),   # D
            (164.81, 196.0, 246.94, 329.63),  # Em
            (130.81, 164.81, 196.0, 261.63),  # C
        ),
        'bass_hz': (49.0, 73.42, 41.2, 65.41),
        'chord_len': 3.5,
        'pulse_hz': 1.5,
        'gain': 0.095,
    },
    'documentary': {
        'chords': (
            (98.0, 116.54, 146.83, 196.0),    # Gm
            (87.31, 110.0, 130.81, 174.61),   # F
            (116.54, 146.83, 174.61, 233.08), # Bb
            (110.0, 130.81, 164.81, 220.0),   # Am
        ),
        'bass_hz': (49.0, 43.65, 58.27, 55.0),
        'chord_len': 5.0,
        'pulse_hz': 0.5,
        'gain': 0.11,
    },
}


def soundtrack(path, length, cuts, music, sfx, mood='cinematic'):
    """Generate rich evolving chord progressions, sub-bass pulse, and cinematic whoosh/hit SFX."""
    cfg = _MUSIC_MOODS.get(mood, _MUSIC_MOODS['cinematic'])
    chords = cfg['chords']
    basses = cfg['bass_hz']
    chord_len = cfg['chord_len']
    pulse_hz = cfg['pulse_hz']
    gain = cfg['gain']
    samples = round(length * SAMPLE_RATE)
    fade_s = min(1.2, max(0.2, length * 0.08))
    rng = np.random.default_rng(42)

    with wave.open(str(path), 'wb') as audio:
        audio.setparams((1, 2, SAMPLE_RATE, 0, 'NONE', 'not compressed'))
        for start in range(0, samples, SAMPLE_RATE):
            end = min(start + SAMPLE_RATE, samples)
            t = np.arange(start, end, dtype=np.float64) / SAMPLE_RATE
            value = np.zeros(end - start, dtype=np.float64)

            if music:
                chord_idx = (np.floor(t / chord_len).astype(np.int64)) % len(chords)
                pad = np.zeros_like(t)
                for ci in range(len(chords)):
                    mask = chord_idx == ci
                    if not np.any(mask):
                        continue
                    tm = t[mask]
                    # Warm slightly detuned pad + octave shimmer + deep sub-bass
                    local_pos = (tm % chord_len) / chord_len
                    swell = 0.72 + 0.28 * np.sin(np.pi * local_pos)
                    layer = np.zeros_like(tm)
                    for freq in chords[ci]:
                        layer += (0.65 * np.sin(2 * np.pi * freq * tm)
                                  + 0.25 * np.sin(2 * np.pi * (freq * 1.003) * tm)
                                  + 0.10 * np.sin(2 * np.pi * (freq * 2.0) * tm))
                    sub = 0.9 * np.sin(2 * np.pi * basses[ci] * tm)
                    pad[mask] = (layer / len(chords) + sub * 0.42) * swell

                # Gentle rhythmic pulse (stronger for epic/upbeat)
                if mood in ('epic', 'upbeat'):
                    beat = 0.62 + 0.38 * (np.maximum(0.0, np.sin(np.pi * pulse_hz * t)) ** 2)
                else:
                    beat = 0.80 + 0.20 * np.sin(2 * np.pi * pulse_hz * 0.5 * t)

                # Smooth master fade-in / fade-out
                fade_in = np.clip(t / fade_s, 0.0, 1.0)
                fade_out = np.clip((length - t) / fade_s, 0.0, 1.0)
                value += pad * beat * fade_in * fade_out * gain

            if sfx:
                for cut in cuts:
                    # 0.38s cinematic whoosh + low sub-hit transition accent
                    if cut >= end / SAMPLE_RATE or cut + 0.38 <= start / SAMPLE_RATE:
                        continue
                    active = (t >= cut) & (t < cut + 0.38)
                    dt = t[active] - cut
                    env_hit = np.exp(-11.0 * dt)
                    sub_drop = np.sin(2 * np.pi * (145.0 * dt - 150.0 * dt * dt)) * env_hit * 0.22
                    whoosh_env = np.sin(np.pi * np.clip(dt / 0.34, 0.0, 1.0)) ** 1.6
                    noise = rng.standard_normal(dt.size) * 0.075 * whoosh_env
                    # Smooth noise slightly so it sounds airy rather than harsh
                    if noise.size > 5:
                        kernel = np.ones(5) / 5.0
                        noise = np.convolve(noise, kernel, mode='same')
                    chime = np.sin(2 * np.pi * (620.0 * dt - 380.0 * dt * dt)) * np.exp(-15.0 * dt) * 0.08
                    value[active] += sub_drop + noise + chime

            pcm = (np.clip(value, -1, 1) * 32767).astype('<i2')
            audio.writeframesraw(pcm.tobytes())


def render_video(p, d, styles, progress):
    directory = Path(d).resolve()
    target = validate_target(p.get('target_seconds'))
    pacing_mode = validate_pacing_mode(p.get('pacing_mode', 'exact'), target)
    scenes = p.get('scenes')
    if not isinstance(scenes, list) or not 1 <= len(scenes) <= MAX_SCENES:
        raise ValueError('A render needs one to forty narration scenes')
    board = p.get('storyboard', [])
    if not isinstance(board, list):
        raise ValueError('Invalid storyboard')
    metadata = [board[i] if i < len(board) and isinstance(board[i], dict) else {}
                for i in range(len(scenes))]
    total_steps = 2 * len(scenes) + 3
    progress(0, total_steps)

    # All speech is created and measured before drawing any visual frames. These
    # conversions preserve every audio sample; they do not impose a time limit.
    narration_paths, measurements, timings = [], [], []
    for i, text in enumerate(scenes):
        wav = directory / f'{i}.wav'
        _, words = synthesize(text, wav, p, duration)
        pcm = directory / f'{i}.pcm.wav'
        run(['ffmpeg', '-nostdin', '-y', '-v', 'error', '-i', str(wav), '-vn',
             '-ar', str(SAMPLE_RATE), '-ac', '2', '-c:a', 'pcm_s16le', str(pcm)], directory)
        measurements.append(pcm_samples(pcm))
        narration_paths.append(pcm)
        timings.append(words)
        progress(i + 1, total_steps)

    plan = allocate_frames(measurements, [scene.get('duration', 0) for scene in metadata], target, pacing_mode)
    assemble_narration(directory / 'narration.wav', narration_paths, plan)
    p.update(plan.receipt())

    base_bg, base_fg = styles[p['style']]
    ref = p.get('reference_style') or {}
    base_bg, base_fg = ref.get('background', base_bg), ref.get('foreground', base_fg)
    font_arg = _resolve_font_arg(p.get('language'))
    preset = os.getenv('FFMPEG_PRESET', 'veryfast').strip() or 'veryfast'
    clips, cuts, subtitles, records, caption_warnings = [], [], [], [], []
    elapsed_frames = 0
    for i, (text, scene, count, words) in enumerate(zip(scenes, metadata, plan.scene_frames, timings)):
        # A recipe belongs to this scene. Reset from the project palette so
        # a selected palette cannot leak into a later reference-only scene.
        reference = scene_reference(scene, base_bg, base_fg)
        bg, fg = ((reference['background'], reference['foreground'])
                  if reference is not None else (base_bg, base_fg))
        seconds = count / FPS
        offset = elapsed_frames / FPS
        visual_info = resolve_visual(text, scene, p.get('language', 'en'))
        layout = headline_layout(visual_info['headline'])
        (directory / f'{i}.txt').write_text(layout['text'], encoding='utf-8')
        caption = captions(directory / f'{i}.ass', words, p.get('language', 'en'), p.get('caption_mode', 'karaoke'))
        subtitles.extend((item['start'] + offset, item['end'] + offset, item['text'])
                         for item in caption['segments'])
        caption_warnings.extend(caption['warnings'])
        trans = scene.get('transition', p.get('transition', 'fade'))
        visual = scene.get('visual', 'orbit')
        source_filter = 'scale=1080:1920'
        # Subject and headline are visible on the same first frame as speech.
        # Secondary accents may move; essential content never fades to black,
        # slides offscreen or disappears during the final spoken word.
        imported = 'media_asset_id' in scene
        if imported:
            media, media_path = studio_media.render_source(p, scene, directory)
            source, source_filter = studio_media.ffmpeg_source(media, media_path, scene)
            if scene.get('media_fit', 'cover') == 'contain':
                source_filter += f',pad=1080:1920:(ow-iw)/2:(oh-ih)/2:color=0x{bg}'
            source_filter += ',setsar=1'
            if media['kind'] == 'video':
                # Preserve the narration clock: extend only the visual ending.
                # The imported video's audio is never mapped into the final mix.
                source_filter += ',tpad=stop_mode=clone:stop_duration=240'
            source_filter += (',drawbox=x=0:y=0:w=1080:h=600:color=black@0.66:t=fill'
                              ',drawbox=x=0:y=1330:w=1080:h=590:color=black@0.72:t=fill'
                              f',drawbox=x=100:y=560:w=880:h=4:color=0x{fg}:t=fill')
        elif visual in ('cube3d', 'torus3d') and scene.get('visual_kind', 'auto') == 'auto':
            from motion3d import frames
            frames(directory / f'{i}-3d.mp4', visual, seconds, bg, fg)
            source = ['-i', f'{i}-3d.mp4']
            visual_info.update(kind=visual, source='legacy3d', needs_review=True)
            # Reframe the older 540p geometry into the same art region used by
            # the new illustrations, leaving the headline and captions clear.
            source_filter += f',crop=1080:660:0:300,pad=1080:1920:0:600:color=0x{bg}'
        else:
            render_scene_base(directory / f'{i}-visual.mp4', visual_info['kind'], count,
                              bg, fg, amplitudes=narration_envelope(narration_paths[i], count),
                              transition=trans)
            source = ['-i', f'{i}-visual.mp4']
        text_color = 'F7F8FC' if imported else headline_color(bg)
        label_color = 'F7F8FC' if imported else fg
        if imported and media['kind'] == 'video':
            # Preserve imported video framing and frozen tail frames without zoompan drift.
            motion_filter = "eq=contrast=1.06:saturation=1.10,vignette=angle=PI/5"
        else:
            # Dynamic alternating camera motion behind crisp stationary headline & captions
            cam_mode = i % 4
            if cam_mode == 0:
                # Slow cinematic push-in (1.00 -> 1.09)
                z_expr = f"1+0.09*min(on/{max(1, count)},1)"
                x_expr = "iw/2-(iw/zoom/2)"
                y_expr = "ih/2-(ih/zoom/2)"
            elif cam_mode == 1:
                # Subtle pan left -> right with 1.06x crop
                z_expr = "1.06"
                x_expr = f"(iw-iw/zoom)*min(on/{max(1, count)},1)"
                y_expr = "ih/2-(ih/zoom/2)"
            elif cam_mode == 2:
                # Dramatic slow pull-out (1.09 -> 1.00)
                z_expr = f"1.09-0.09*min(on/{max(1, count)},1)"
                x_expr = "iw/2-(iw/zoom/2)"
                y_expr = "ih/2-(ih/zoom/2)"
            else:
                # Subtle pan right -> left with 1.06x crop
                z_expr = "1.06"
                x_expr = f"(iw-iw/zoom)*(1-min(on/{max(1, count)},1))"
                y_expr = "ih/2-(ih/zoom/2)"
            motion_filter = (
                f"zoompan=z='{z_expr}':x='{x_expr}':y='{y_expr}':d=1:s=1080x1920:fps={FPS},"
                "eq=contrast=1.06:saturation=1.10,"
                "vignette=angle=PI/5"
            )
        vf = (f"{source_filter},{motion_filter},drawtext=font='DejaVu Sans':text='REELS STUDIO':"
              f"fontcolor=0x{label_color}:fontsize=28:x=100:y=110,"
              f"drawtext=font='DejaVu Sans':text='{i+1:02d} / {len(scenes):02d}':"
              f"fontcolor=0x{label_color}:fontsize=28:x=w-tw-100:y=110,"
              f"drawtext={font_arg}:textfile={i}.txt:expansion=none:"
              f"fontcolor=0x{text_color}:fontsize={layout['font_size']}:"
              f"line_spacing={layout['line_spacing']}:x=(w-tw)/2:y=270+(280-th)/2")
        if caption['effective_mode'] != 'off':
            vf += f',ass={i}.ass'
        record = scene_record(visual_info, caption, elapsed_frames, count, measurements[i])
        if reference is not None:
            record['style_reference'] = reference
        if imported:
            record['media_source'] = studio_media.receipt(p, scene, count)
        records.append(record)
        clip = f'{i}.mp4'
        # Independent video-only clips cannot accumulate AAC encoder priming.
        # Closed GOPs are at most two seconds; scene boundaries also start an IDR.
        run(['ffmpeg', '-nostdin', '-y', '-v', 'error', *source, '-vf', vf,
             '-an', '-frames:v', str(count), '-r', str(FPS), '-fps_mode', 'cfr',
             '-c:v', 'libx264', '-threads', '2', '-preset', preset, '-crf', '18', '-pix_fmt', 'yuv420p',
             '-bf', '0', '-g', str(FPS * 2), '-keyint_min', str(FPS * 2), '-sc_threshold', '0',
             '-flags', '+cgop', '-x264-params', 'open-gop=0', '-video_track_timescale', '30000', clip], directory)
        clips.append(clip)
        cuts.append(offset)
        elapsed_frames += count
        progress(len(scenes) + i + 1, total_steps)

    p['visual_sync'] = build_report(p, records, caption_warnings)

    (directory / 'captions.srt').write_text(
        '\n'.join(f'{i+1}\n{stamp(a)} --> {stamp(b)}\n{word}\n'
                  for i, (a, b, word) in enumerate(subtitles)), encoding='utf-8')
    (directory / 'concat.txt').write_text(''.join(
        f"file '{clip}'\nduration {count / FPS:.12f}\n" for clip, count in zip(clips, plan.scene_frames)), encoding='utf-8')
    # MP4 container duration rounds fractional scene lengths. Rebuild timestamps
    # from the sequential frame count so these rounding errors cannot accumulate.
    # All clips explicitly use zero B-frames, so presentation and decode order agree.
    run(['ffmpeg', '-nostdin', '-y', '-v', 'error', '-f', 'concat', '-safe', '0', '-i', 'concat.txt',
         '-an', '-c:v', 'copy', '-bsf:v', 'setts=pts=N*1000:dts=N*1000:duration=1000:time_base=1/30000',
         '-video_track_timescale', '30000', 'joined.mp4'], directory)
    progress(total_steps - 2, total_steps)
    soundtrack(directory / 'sound.wav', plan.total_frames / FPS, cuts,
               p.get('music', True), p.get('sfx', True), p.get('music_mood', 'cinematic'))
    aspect = p.get('aspect_ratio', '9:16')
    target_w, target_h = ASPECT_RATIOS.get(aspect, (1080, 1920))
    # Both PCM inputs already have the exact planned sample count. Encode AAC
    # once; no -shortest, -t or speech trimming is used to force a target to fit.
    mix = (f"[1:a]volume={p.get('voice_volume', 1)}[speech];"
           f"[2:a]volume={p.get('music_volume', 1)},aformat=channel_layouts=stereo[bed];"
           '[speech][bed]amix=inputs=2:duration=first:normalize=0,alimiter=limit=0.95:latency=1[a]')
    if (target_w, target_h) != (1080, 1920):
        # Clean cinema blurred-backdrop framing for YouTube 16:9, Scope 21:9, Square 1:1, Feed 4:5
        reframe = (
            f"[0:v]split=2[bg][fg];"
            f"[bg]scale={target_w}:{target_h}:force_original_aspect_ratio=increase,"
            f"crop={target_w}:{target_h},boxblur=24:6,eq=brightness=-0.16[bg2];"
            f"[fg]scale=-2:{target_h}:force_original_aspect_ratio=decrease[fg2];"
            f"[bg2][fg2]overlay=(W-w)/2:(H-h)/2,setsar=1[vout];"
        )
        run(['ffmpeg', '-nostdin', '-y', '-v', 'error', '-i', 'joined.mp4', '-i', 'narration.wav',
             '-i', 'sound.wav', '-filter_complex', reframe + mix, '-map', '[vout]', '-map', '[a]',
             '-c:v', 'libx264', '-threads', '2', '-preset', 'veryfast', '-crf', '18', '-pix_fmt', 'yuv420p',
             '-video_track_timescale', '30000', '-movie_timescale', str(SAMPLE_RATE),
             '-c:a', 'aac', '-profile:a', 'aac_low',
             '-ar', str(SAMPLE_RATE), '-ac', '2', '-b:a', '192k', '-movflags', '+faststart', 'video.mp4'], directory)
    else:
        run(['ffmpeg', '-nostdin', '-y', '-v', 'error', '-i', 'joined.mp4', '-i', 'narration.wav',
             '-i', 'sound.wav', '-filter_complex', mix, '-map', '0:v:0', '-map', '[a]',
             '-c:v', 'copy', '-video_track_timescale', '30000', '-movie_timescale', str(SAMPLE_RATE),
             '-c:a', 'aac', '-profile:a', 'aac_low',
             '-ar', str(SAMPLE_RATE), '-ac', '2', '-b:a', '192k', '-movflags', '+faststart', 'video.mp4'], directory)
    progress(total_steps - 1, total_steps)
    p.update(verify_output(directory / 'video.mp4', plan.total_frames, target, pacing_mode))
    progress(total_steps, total_steps)

