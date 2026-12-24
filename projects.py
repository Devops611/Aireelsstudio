"""Account-scoped project validation and durable submission; no render threads."""
import json
import math
import re
import tempfile
import uuid
from pathlib import Path

import timeline
import studio_media
from duration_policy import (
    MAX_SCENES, MAX_SCENE_CHARS, MAX_VIDEO_SECONDS, fit_report,
    normalized_text, split_script, validate_script, validate_scenes,
    validate_pacing_mode, validate_speed, validate_target,
)

STYLES = {"cinematic": ("101124", "A78BFA"), "minimal": ("F4F4F4", "243447"),
          "neon": ("071A26", "22D3EE"), "bold": ("171717", "FACC15")}
IDENTIFIER = re.compile(r"[0-9a-f]{32}\Z")


def valid_id(value):
    if not isinstance(value, str) or not IDENTIFIER.fullmatch(value):
        raise ValueError("Invalid identifier")
    return value


def model_source(value):
    """Bounded informational provenance; never a credential or authorization."""
    if not isinstance(value, dict):
        raise ValueError('Invalid model source')
    result = {'connection_id': valid_id(value.get('connection_id'))}
    for key in ('connection_revision', 'route_revision'):
        number = value.get(key)
        if type(number) is not int or not 0 <= number <= 2147483647:
            raise ValueError('Invalid model source revision')
        result[key] = number
    for key, allowed in (('adapter', ('openai', 'anthropic', 'gemini', 'ollama')),
                         ('transport', ('direct', 'bridge'))):
        if value.get(key) not in allowed:
            raise ValueError('Invalid model source protocol')
        result[key] = value[key]
    model = value.get('model')
    if not isinstance(model, str) or not 1 <= len(model) <= 240 or any(ord(ch) < 32 or ord(ch) == 127 for ch in model):
        raise ValueError('Invalid model source ID')
    result['model'] = model
    return result


def workspace(root, uid):
    folder = Path(root) / valid_id(uid)
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    return folder


def _prepared_scenes(x):
    """Keep narration and custom scene settings in an unambiguous mapping."""
    if not isinstance(x, dict):
        raise ValueError("Project must be a JSON object")
    script = validate_script(x.get('script', ''))
    target = validate_target(x.get('target_seconds'))
    pacing_mode = validate_pacing_mode(x.get('pacing_mode', 'exact'), target)
    transition = x.get('transition', 'fade')
    if transition not in ('fade', 'slide', 'zoom'):
        raise ValueError('Unsupported transition')
    board = x.get('storyboard', [])
    if (not isinstance(board, list) or len(board) > MAX_SCENES
            or any(not isinstance(scene, dict) for scene in board)):
        raise ValueError('Storyboard must contain up to 40 scene objects')
    if board and any('narration' in scene for scene in board):
        if not all('narration' in scene for scene in board):
            raise ValueError('Include narration in every storyboard scene, or use a metadata-only storyboard')
        scenes = validate_scenes([scene['narration'] for scene in board])
        if normalized_text(' '.join(scenes)) != normalized_text(script):
            raise ValueError('Storyboard narration must preserve the complete script in order; update the script with your edited scenes')
    elif board:
        # Existing short, line-based boards keep their original scene indexes.
        # Automatically splitting a long line here would move custom timing or
        # visual choices to unrelated narration, so require preparation first.
        scenes = [line.strip() for line in script.splitlines() if line.strip()]
        if len(scenes) > MAX_SCENES or any(len(scene) > MAX_SCENE_CHARS for scene in scenes):
            raise ValueError('With a metadata-only storyboard, use up to 40 script lines of 300 characters; prepare a long script before adding scene settings')
        scenes = validate_scenes(scenes)
    else:
        scenes = split_script(script)
    board = [dict({'transition': transition}, **scene) for scene in board]
    board.extend({'transition': transition} for _ in range(len(scenes) - len(board)))
    return target, pacing_mode, scenes, timeline.validate(board, len(scenes), target_seconds=target)


def prepare_script(x, root=None, uid=None):
    """Prepare one complete script locally; estimates never truncate narration."""
    target, pacing_mode, scenes, board = _prepared_scenes(x)
    report = fit_report(scenes, [scene['duration'] for scene in board], target,
                        pacing_mode, x.get('speed', 0))
    estimate = report['estimated_speech_seconds']
    limit = target if target is not None else MAX_VIDEO_SECONDS
    warnings = ['Heuristic only: speech time is estimated from text and speaking speed. The renderer measures the actual voice and never cuts narration to make it fit.']
    if report['status'] == 'likely_overflow':
        warnings.append('Estimated narration, scene tails and manual minimums need longer than the '+str(limit)+'-second limit. Shorten the script, reduce your scene minimums, or choose a longer target up to 240 seconds; actual voice timing decides whether it fits.')
    elif report['status'] == 'substantial_holds':
        warnings.append('Estimated added holds exceed 25% of the video. Review scene minimums'+
                        (' or choose Natural narration to avoid filling the entire target.'
                         if pacing_mode == 'exact' and target is not None else
                         '; Natural narration preserves them and adds a short tail after each scene.'))
    if target is None:
        warnings.append('Automatic timing still has a hard 240-second maximum. Narration that exceeds it is rejected, not trimmed.')
    from visual_composer import resolve_visual
    prepared = [dict(narration=text, **scene,
                     visual_review=resolve_visual(text, scene, x.get('language', 'en')))
                for text, scene in zip(scenes, board)]
    if root is not None and uid is not None:
        for scene in prepared:
            if 'media_asset_id' in scene:
                source = studio_media.validate_scene(root, uid, scene)
                scene['media_review'] = dict(source, source_audio='muted',
                                            end_behavior='freeze_last_frame' if source['kind'] == 'video' else 'hold_image',
                                            semantic_match_verified=False)
    if any('media_asset_id' in scene for scene in prepared):
        warnings.append('Imported visuals keep their scene narration and captions. Source audio is muted; a short video freezes its last frame to cover the scene. Review that the selected media matches the narration.')
    from style_catalog import planning_reference
    for scene in prepared:
        reference = planning_reference(scene)
        if reference is not None:
            scene['style_review'] = dict(reference, narration=scene['narration'])
    if any('style_review' in scene for scene in prepared):
        warnings.append('Style recipes provide construction, surface, lighting and movement directions for review. Only an explicitly selected palette changes this renderer; recipe geometry and materials are not generated. Keep the scene subject aligned with your narration.')
    warnings.append('Review each visual subject before rendering. Automatic illustration selection uses a limited keyword vocabulary; it does not verify arbitrary subject matter or retrieve footage.')
    if x.get('voice_provider', 'offline') == 'offline' and x.get('alignment', 'native') == 'native':
        warnings.append('Offline speech has estimated phrase timing. Requested karaoke falls back to plain captions until trustworthy word timestamps are available.')
    return {'target_seconds': target, 'pacing_mode': pacing_mode,
            'scenes': prepared,
            'estimated_speech_seconds': estimate, 'fit_report': report, 'warnings': warnings}


def validate(root, uid, x):
    target, pacing_mode, scenes, board = _prepared_scenes(x)
    style = x.get("style", "cinematic")
    if style not in STYLES:
        raise ValueError("Choose a supported visual style")
    p = {"id": uuid.uuid4().hex, "title": str(x.get("title") or "Untitled")[:100],
         "style": style, "scenes": scenes, "storyboard": board,
         "target_seconds": target, "pacing_mode": pacing_mode, "status": "queued", "progress": 0}
    selected_media = {}
    for scene in board:
        if 'media_asset_id' in scene:
            source = studio_media.validate_scene(root, uid, scene)
            selected_media[source['id']] = source
    if selected_media:
        p['media_assets'] = selected_media
    choices = {"language": ("en", "bn"), "transition": ("fade", "slide", "zoom"),
               "voice_provider": ("offline", "edge"), "voice_gender": ("female", "male"),
               "alignment": ("native", "whisper"), "caption_mode": ("karaoke", "plain", "off"),
               "aspect_ratio": ("9:16", "16:9", "21:9", "1:1", "4:5"),
               "music_mood": ("cinematic", "epic", "upbeat", "lofi", "corporate", "documentary")}
    for key, values in choices.items():
        p[key] = x.get(key, values[0])
        if p[key] not in values:
            raise ValueError("Unsupported " + key.replace("_", " "))
    voice_name = x.get("voice_name")
    if voice_name:
        import voice as voice_mod
        if voice_name not in voice_mod.NEURAL_VOICES:
            raise ValueError("Unsupported voice_name")
        p["voice_name"] = voice_name
    else:
        p["voice_name"] = ""
    p["speed"] = validate_speed(x.get('speed', 0))
    for flag in ("music", "sfx"):
        p[flag] = x.get(flag, True)
        if not isinstance(p[flag], bool):
            raise ValueError(flag + " must be true or false")
    for key in ("voice_volume", "music_volume"):
        p[key] = timeline.volume(x.get(key, 1))
    sid = x.get("reference_style")
    p["reference_style"] = None
    if sid:
        valid_id(sid)
        f = workspace(root, uid) / "styles" / (sid + ".json")
        if not f.is_file():
            raise ValueError("Reference style is unavailable in this account")
        ref = json.loads(f.read_text())
        for key in ("background", "foreground"):
            if not re.fullmatch(r"[0-9A-Fa-f]{6}", str(ref.get(key, ""))):
                raise ValueError("Invalid reference palette")
        if ref.get("transition") not in choices["transition"] or ref.get("visual") not in ("orbit", "grid", "pulse"):
            raise ValueError("Invalid reference motion")
        if not isinstance(ref.get("motion_rate"), (int, float)) or not math.isfinite(ref["motion_rate"]) or not 0 <= ref["motion_rate"] <= 20:
            raise ValueError("Invalid reference motion rate")
        p["reference_style"] = ref
    metadata = x.get("publishing", {})
    if not isinstance(metadata, dict) or len(json.dumps(metadata)) > 16000:
        raise ValueError("Invalid publishing metadata")
    p["publishing"] = metadata
    if x.get('model_source') is not None:
        p['model_source'] = model_source(x['model_source'])
    if x.get("batch_id"):
        p["batch_id"] = valid_id(x["batch_id"])
    return p


def quote(root, uid, x):
    p = validate(root, uid, x)
    scenes = len(p["scenes"])
    three_d = sum(timeline.uses_3d(s) for s in p["storyboard"])
    return {"credits": scenes + three_d, "scenes": scenes, "three_d_scenes": three_d,
            "target_seconds": p['target_seconds'], "pacing_mode": p['pacing_mode'],
            "rule": "1 credit per scene, plus 1 credit per 3D scene. Charged only on success."}


def submit(db, root, uid, x, idempotency_key=None):
    import billing
    import render_queue
    p = validate(root, uid, x)
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        billing.ensure_in_transaction(c, billing.workspace_owner(c, uid))
        return render_queue.enqueue(c, uid, p, idempotency_key=idempotency_key)


def submit_batch(db, root, uid, x, *, generate=None, model_source=None, check_current=None):
    import automation
    import billing
    import render_queue
    bid = uuid.uuid4().hex
    items = [validate(root, uid, dict(item, batch_id=bid)) for item in
             automation.batch(x, generate=generate, model_source=model_source)]
    # Validation and all reservations succeed together, or the entire batch is
    # rolled back. No partial charge/job list if a later item exceeds credits.
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        if check_current is not None:
            check_current(c)
        billing.ensure_in_transaction(c, billing.workspace_owner(c, uid))
        jobs = [render_queue.enqueue(c, uid, p) for p in items]
    return {"batch_id": bid, "jobs": jobs}


def listing(db, root, uid):
    import render_queue
    jobs = render_queue.list_jobs(db, uid)
    known = {p["id"] for p in jobs}
    folder = workspace(root, uid) / "projects"
    legacy = []
    for f in sorted(folder.glob("*/project.json"), reverse=True):
        if f.parent.name in known or not IDENTIFIER.fullmatch(f.parent.name):
            continue
        try:
            p = json.loads(f.read_text())
            if p.get("id") != f.parent.name:
                continue
            p["legacy"] = True
            if p.get("status") in ("queued", "rendering"):
                p.update(status="failed", error="Interrupted v1.8 job. Retry to enter the durable queue.")
            legacy.append(p)
        except (ValueError, OSError):
            continue
        if len(legacy) >= 100:
            break
    return jobs + legacy


def ready(db, root, uid, pid):
    valid_id(pid)
    with db() as c:
        row = c.execute("SELECT status FROM render_jobs WHERE uid=? AND id=?", (uid, pid)).fetchone()
    if row:
        return row[0] == "ready"
    f = workspace(root, uid) / "projects" / pid / "project.json"
    if f.is_file():
        return json.loads(f.read_text()).get("status") == "ready"
    return False


def retry(db, root, uid, pid):
    import render_queue
    valid_id(pid)
    with db() as c:
        row = c.execute("SELECT id FROM render_jobs WHERE uid=? AND id=?", (uid, pid)).fetchone()
    if row:
        return render_queue.retry(db, uid, pid)
    old = next((p for p in listing(db, root, uid) if p["id"] == pid), None)
    if not old or old.get("status") != "failed":
        raise ValueError("Only failed or cancelled projects can be retried")
    x = dict(old, script="\n".join(old["scenes"]), reference_style=(old.get("reference_style") or {}).get("id"))
    return submit(db, root, uid, x, "legacy-retry-" + pid)


def list_styles(root, uid):
    folder = workspace(root, uid) / "styles"
    folder.mkdir(exist_ok=True)
    result = []
    for f in folder.glob("*.json"):
        if IDENTIFIER.fullmatch(f.stem):
            try:
                result.append(json.loads(f.read_text()))
            except (ValueError, OSError):
                pass
    return result


def save_style(root, uid, data, name, authorize=None):
    from style_engine import analyze
    if not data:
        raise ValueError("Choose a reference video")
    folder = workspace(root, uid) / "styles"
    folder.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="style-") as tmp:
        source = Path(tmp) / "reference.video"
        source.write_bytes(data)
        preset = analyze(source, name[:100])
    target = folder / (valid_id(preset["id"]) + ".json")
    if authorize:
        # Heavy analysis happens before taking the short authorization lock.
        # Membership and session validity are rechecked at the actual write.
        with authorize():
            target.write_text(json.dumps(preset))
    else:
        target.write_text(json.dumps(preset))
    return preset
