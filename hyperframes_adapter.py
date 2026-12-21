"""Internal interchange manifest; native HyperFrames execution remains pending."""
import json
from duration_policy import FPS, MAX_VIDEO_SECONDS, validate_pacing_mode

def export_scene_manifest(project, path):
    # Keep exact frame positions for downstream editing, without presenting this
    # internal schema as an official HyperFrames integration contract.
    durations = project.get('actual_durations', [])
    storyboard = project.get('storyboard', [])
    pacing_mode = validate_pacing_mode(project.get('pacing_mode', 'exact'), project.get('target_seconds'))
    scene_timing = project.get('scene_timing', [])
    scenes = []
    cursor = 0
    for index, text in enumerate(project['scenes']):
        item = dict(storyboard[index] if index < len(storyboard) else {}, text=text)
        if index < len(durations):
            frames = round(durations[index] * FPS)
            item.update(start_frame=cursor, end_frame=cursor + frames,
                        frames=frames, duration=frames / FPS)
            if index < len(scene_timing):
                measured = scene_timing[index]
                for key in ('narration_seconds', 'added_hold_seconds'):
                    if key in measured:
                        item[key] = measured[key]
            cursor += frames
        scenes.append(item)
    manifest = {
        'schema': 'ai-reels-studio.scene-manifest.v2.7',
        'integration_status': 'Internal interchange; native HyperFrames execution pending',
        'width': 1080, 'height': 1920, 'fps': FPS,
        'max_duration_seconds': MAX_VIDEO_SECONDS,
        'target_seconds': project.get('target_seconds'),
        'pacing_mode': pacing_mode,
        'style': project['style'], 'transition': project.get('transition', 'fade'),
        'scenes': scenes,
    }
    if durations:
        manifest.update(actual_frames=cursor, duration=cursor / FPS)
        for key in ('timing_mode', 'narration_seconds', 'added_hold_seconds', 'unused_target_seconds'):
            if key in project:
                manifest[key] = project[key]
    if 'visual_sync' in project:
        from visual_sync import validate_report
        manifest['visual_sync'] = validate_report(project['visual_sync'], project)
    if project.get('media_assets'):
        from studio_media import bindings
        manifest['media_assets'] = bindings(project)
    path.write_text(json.dumps(manifest, indent=2, ensure_ascii=False), encoding='utf-8')
