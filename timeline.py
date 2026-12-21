import math
import unicodedata

from duration_policy import MAX_SCENES, MAX_VIDEO_SECONDS, validate_target
from style_catalog import validate_selection
from studio_media import scene_fields

VISUAL_KINDS = ('auto', 'idea', 'workflow', 'model', 'voice', 'video',
                'publishing', 'analytics', 'education', 'nature', 'typography')


def uses_3d(scene):
    return ('media_asset_id' not in scene
            and scene.get('visual') in ('cube3d', 'torus3d')
            and scene.get('visual_kind', 'auto') == 'auto')


def visual_metadata(scene):
    """Preserve authored subject choices without changing legacy fingerprints."""
    result = validate_selection(scene)
    result.update(scene_fields(scene))
    if 'visual_kind' in scene:
        if scene['visual_kind'] not in VISUAL_KINDS:
            raise ValueError('Choose a supported visual subject')
        result['visual_kind'] = scene['visual_kind']
    if 'headline' in scene:
        headline = scene['headline']
        if (not isinstance(headline, str) or len(headline) > 72
                or any(unicodedata.category(ch) in ('Cc', 'Cs') for ch in headline)):
            raise ValueError('Scene headline must be at most 72 characters on one line')
        result['headline'] = headline.strip()
    return result

def volume(x):
    x=float(x)
    if not math.isfinite(x) or not 0<=x<=2: raise ValueError('Invalid volume')
    return x

def validate(items, n, target_seconds=None):
    """Validate scene minima against the same hard cap used by the renderer.

    Zero retains automatic scene timing. A minimum is not a promise that the
    narration fits it; the renderer measures the complete synthesized speech.
    Legacy MAX_TIMELINE_SECONDS cannot increase or weaken the 240-second cap.
    """
    target = validate_target(target_seconds)
    if type(n) is not int or not 1 <= n <= MAX_SCENES:
        raise ValueError('Timeline requires 1–40 narration scenes')
    if (not isinstance(items, list) or len(items) > n
            or any(not isinstance(scene, dict) for scene in items)):
        raise ValueError('Storyboard must contain no more scene objects than the script')
    result = []
    for i in range(n):
        scene = items[i] if i < len(items) else {}
        duration = scene.get('duration', 0)
        if (isinstance(duration, bool) or not isinstance(duration, (int, float))
                or not 0 <= duration <= MAX_VIDEO_SECONDS or not math.isfinite(duration)):
            raise ValueError('Scene duration must be a finite number from 0 to 240 seconds')
        transition = scene.get('transition', 'fade')
        visual = scene.get('visual', 'orbit')
        if transition not in ('fade', 'slide', 'zoom') or visual not in ('orbit', 'grid', 'pulse', 'cube3d', 'torus3d'):
            raise ValueError('Invalid scene transition or visual')
        result.append(dict(duration=float(duration), transition=transition, visual=visual,
                           **visual_metadata(scene)))
    limit = target if target is not None else MAX_VIDEO_SECONDS
    if math.fsum(scene['duration'] for scene in result) > limit:
        raise ValueError('Timeline minimum durations exceed the '+str(limit)+'-second video limit')
    return result
