"""Immutable, workspace-scoped visual uploads and deterministic scene binding.

Only local uploaded bytes are accepted. The web request never supplies a path
or URL to FFmpeg. Render attempts receive hash-checked copies under fixed names.
"""
from __future__ import annotations

from contextlib import nullcontext
import hashlib
import json
import math
import os
from pathlib import Path
import re
import subprocess
import tempfile
import time
import unicodedata
import uuid

MAX_BYTES = 100 * 1024 * 1024
MAX_DIMENSION = 8192
MAX_PIXELS = 36_000_000
MAX_ASSETS = 500
MAX_SECONDS = 240
IDENTIFIER = re.compile(r'[0-9a-f]{32}\Z')
HASH = re.compile(r'[0-9a-f]{64}\Z')
FORMATS = {'.png': ('image', 'image/png', 'image2', ('png',)),
           '.jpg': ('image', 'image/jpeg', 'image2', ('mjpeg',)),
           '.mp4': ('video', 'video/mp4', 'mov', ('h264', 'hevc', 'av1', 'mpeg4', 'vp9')),
           '.mov': ('video', 'video/quicktime', 'mov', ('h264', 'hevc', 'av1', 'mpeg4', 'mjpeg', 'prores', 'dnxhd')),
           '.webm': ('video', 'video/webm', 'matroska', ('vp8', 'vp9', 'av1'))}
BINDING_KEYS = ('id', 'kind', 'extension', 'mime_type', 'bytes', 'sha256',
                'width', 'height', 'duration', 'has_audio', 'codec')


def _id(value):
    if not isinstance(value, str) or not IDENTIFIER.fullmatch(value):
        raise ValueError('Invalid media identifier')
    return value


def _number(value, low, high):
    return type(value) in (int, float) and math.isfinite(value) and low <= value <= high


def scene_fields(scene):
    """Syntax only; ownership and immutable source metadata are resolved later."""
    if 'media_asset_id' not in scene:
        if any(key in scene for key in ('media_fit', 'media_start')):
            raise ValueError('Select a media asset before changing its framing or start')
        return {}
    asset_id = _id(scene['media_asset_id'])
    fit = scene.get('media_fit', 'cover')
    start = scene.get('media_start', 0)
    if fit not in ('cover', 'contain'):
        raise ValueError('Choose cover or contain for imported media')
    if not _number(start, 0, MAX_SECONDS):
        raise ValueError('Media start must be a finite number from 0 to 240 seconds')
    return {'media_asset_id': asset_id, 'media_fit': fit, 'media_start': float(start)}


def _folder(root, uid):
    base = Path(root).resolve()
    workspace = base / _id(uid)
    folder = workspace / 'media'
    if workspace.is_symlink() or folder.is_symlink():
        raise ValueError('Media storage is unavailable')
    return folder


def _binding(value):
    if not isinstance(value, dict) or any(key not in value for key in BINDING_KEYS):
        raise ValueError('Invalid media metadata')
    result = {key: value[key] for key in BINDING_KEYS}
    _id(result['id'])
    extension = result['extension']
    if not isinstance(extension, str) or extension not in FORMATS:
        raise ValueError('Invalid media format')
    kind, mime, _, codecs = FORMATS[extension]
    if (result['kind'] != kind or result['mime_type'] != mime or result['codec'] not in codecs
            or type(result['bytes']) is not int or not 0 < result['bytes'] <= MAX_BYTES
            or not isinstance(result['sha256'], str) or not HASH.fullmatch(result['sha256'])
            or any(type(result[key]) is not int or not 1 <= result[key] <= MAX_DIMENSION
                   for key in ('width', 'height'))
            or result['width'] * result['height'] > MAX_PIXELS
            or not _number(result['duration'], 0, MAX_SECONDS)
            or type(result['has_audio']) is not bool
            or (kind == 'image' and (result['duration'] != 0 or result['has_audio']))
            or (kind == 'video' and result['duration'] <= 0)):
        raise ValueError('Invalid media metadata')
    # Normalized numbers make request identity independent of JSON int/float form.
    result['duration'] = float(result['duration'])
    return result


def _read(root, uid, asset_id):
    folder = _folder(root, uid) / _id(asset_id)
    metadata = folder / 'asset.json'
    if folder.is_symlink() or metadata.is_symlink() or not metadata.is_file():
        raise FileNotFoundError('This media asset is unavailable in the current workspace')
    try:
        if metadata.stat().st_size > 4096:
            raise ValueError()
        value = json.loads(metadata.read_text(encoding='utf-8'))
        binding = _binding(value)
        if value['id'] != asset_id:
            raise ValueError()
        name = value.get('name')
        created = value.get('created_at')
        if (not isinstance(name, str) or not 1 <= len(name) <= 160
                or any(unicodedata.category(c).startswith('C') for c in name)
                or type(created) is not int or created < 0):
            raise ValueError()
        source = folder / ('source' + binding['extension'])
        if source.is_symlink() or not source.is_file() or source.stat().st_size != binding['bytes']:
            raise ValueError()
        return dict(binding, name=name, created_at=created), source
    except (OSError, KeyError, ValueError, TypeError):
        raise ValueError('This media asset is unavailable or damaged') from None


def get(root, uid, asset_id):
    return _read(root, uid, asset_id)[0]


def path(root, uid, asset_id):
    return _read(root, uid, asset_id)[1]


def listing(root, uid):
    folder = _folder(root, uid)
    if not folder.is_dir():
        return []
    items = []
    for entry in folder.iterdir():
        if IDENTIFIER.fullmatch(entry.name):
            try:
                items.append(get(root, uid, entry.name))
            except (ValueError, FileNotFoundError):
                continue
    return sorted(items, key=lambda item: (-item['created_at'], item['id']))[:MAX_ASSETS]


def _signature(data):
    if data.startswith(b'\x89PNG\r\n\x1a\n'):
        return '.png'
    if data.startswith(b'\xff\xd8\xff'):
        return '.jpg'
    if len(data) >= 12 and data[4:8] == b'ftyp':
        return '.mov' if data[8:12] == b'qt  ' else '.mp4'
    if data.startswith(b'\x1a\x45\xdf\xa3'):
        if b'\x42\x82\x84webm' in data[:512]:
            return '.webm'
    raise ValueError('Import a PNG/JPEG image or MP4/MOV/WebM video; this file format is unsupported')


def _input(path, extension):
    _, _, demuxer, _ = FORMATS[extension]
    options = ['-protocol_whitelist', 'file,pipe', '-f', demuxer]
    if demuxer == 'image2':
        options.extend(['-pattern_type', 'none'])
    return options + ['-i', str(path)]


def _probe(source, extension):
    kind, _, _, codecs = FORMATS[extension]
    try:
        output = subprocess.run(['ffprobe', '-v', 'error', *_input(source, extension),
                    '-show_streams', '-show_format', '-of', 'json'],
                    capture_output=True, timeout=20, check=True)
        if len(output.stdout) > 100_000:
            raise ValueError()
        probe = json.loads(output.stdout)
        videos = [s for s in probe.get('streams', []) if s.get('codec_type') == 'video']
        if len(videos) != 1 or len(probe.get('streams', [])) > 8:
            raise ValueError()
        stream = videos[0]
        width, height = stream.get('width'), stream.get('height')
        if (type(width) is not int or type(height) is not int
                or not 1 <= width <= MAX_DIMENSION or not 1 <= height <= MAX_DIMENSION
                or width * height > MAX_PIXELS or stream.get('codec_name') not in codecs):
            raise ValueError()
        seconds = 0.0 if kind == 'image' else float(stream.get('duration') or probe['format']['duration'])
        if not math.isfinite(seconds) or (kind == 'video' and not 0 < seconds <= MAX_SECONDS):
            raise ValueError()
        # A parsed header is not proof the media decodes. Decode a bounded first
        # frame before accepting the immutable original; full decoding is render work.
        decoded = subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-threads', '1',
                        *_input(source, extension), '-map', '0:v:0', '-frames:v', '1',
                        '-vf', 'scale=1:1', '-pix_fmt', 'rgb24', '-an', '-threads', '1', '-f', 'rawvideo', '-'],
                        capture_output=True, timeout=25, check=True)
        if len(decoded.stdout) != 3:
            raise ValueError()
        return {'width': width, 'height': height, 'duration': seconds,
                'codec': stream['codec_name'],
                'has_audio': kind == 'video' and any(s.get('codec_type') == 'audio' for s in probe['streams'])}
    except (subprocess.SubprocessError, OSError, ValueError, KeyError, TypeError):
        raise ValueError('Media must decode correctly, be no longer than 240 seconds, and fit within 8192 pixels per side / 36 megapixels') from None


def upload(root, uid, raw_bytes, filename, kind='auto', authorize=None):
    _id(uid)
    if not isinstance(raw_bytes, (bytes, bytearray)) or not 0 < len(raw_bytes) <= MAX_BYTES:
        raise ValueError('Choose a nonempty media file up to 100 MiB')
    if kind not in ('auto', 'image', 'video'):
        raise ValueError('Choose image or video media')
    extension = _signature(raw_bytes)
    detected, mime, _, _ = FORMATS[extension]
    if kind != 'auto' and detected != kind:
        raise ValueError('Selected media type does not match the file contents')
    if not isinstance(filename, str):
        raise ValueError('Use a valid media filename')
    name = filename.replace('\\', '/').rsplit('/', 1)[-1].strip()
    if not name or len(name) > 160 or any(unicodedata.category(c).startswith('C') for c in name):
        raise ValueError('Media filename must contain 1–160 printable characters')
    folder = _folder(root, uid)
    folder.mkdir(mode=0o700, parents=True, exist_ok=True)
    asset_id = uuid.uuid4().hex
    with tempfile.TemporaryDirectory(prefix='.incoming-', dir=folder) as temporary:
        source = Path(temporary) / ('source' + extension)
        source.write_bytes(raw_bytes)
        os.chmod(source, 0o600)
        metadata = dict(id=asset_id, name=name, kind=detected, mime_type=mime,
                        extension=extension, bytes=len(raw_bytes),
                        sha256=hashlib.sha256(raw_bytes).hexdigest(), created_at=int(time.time()),
                        **_probe(source, extension))
        _binding(metadata)
        manifest = Path(temporary) / 'asset.json'
        manifest.write_text(json.dumps(metadata, ensure_ascii=False), encoding='utf-8')
        os.chmod(manifest, 0o600)
        # Session/membership is rechecked at publication, after the slow decoder.
        with authorize() if authorize else nullcontext():
            if sum(1 for entry in folder.iterdir() if IDENTIFIER.fullmatch(entry.name)) >= MAX_ASSETS:
                raise ValueError('This workspace has reached its 500 imported-media limit')
            destination = folder / asset_id
            if destination.exists():
                raise ValueError('Media identifier collision; import again')
            Path(temporary).rename(destination)
    return metadata


def validate_scene(root, uid, scene):
    fields = scene_fields(scene)
    if not fields:
        return None
    try:
        source = _binding(get(root, uid, fields['media_asset_id']))
    except FileNotFoundError:
        raise ValueError('A selected media asset is unavailable in this workspace; import it again or remove it from the scene') from None
    _validate_start(fields, source)
    return source


def _validate_start(scene, source):
    start = scene.get('media_start', 0.0)
    if source['kind'] == 'image' and start != 0:
        raise ValueError('A still image starts at zero seconds')
    if source['kind'] == 'video' and start > max(0, source['duration'] - 1 / 30):
        raise ValueError('Media start must leave at least one video frame before the end of the source')


def bindings(project):
    """Canonical, path-free snapshots for a queued project; preserve old shape."""
    scenes = project.get('storyboard', [])
    ids = {scene['media_asset_id'] for scene in scenes if 'media_asset_id' in scene}
    supplied = project.get('media_assets', {})
    if not ids:
        if supplied:
            raise ValueError('Media metadata must belong to a selected scene')
        return {}
    if not isinstance(supplied, dict) or set(supplied) != ids:
        raise ValueError('Resolve each selected media asset before queuing a render')
    result = {}
    for asset_id in sorted(ids):
        source = _binding(supplied[asset_id])
        if source['id'] != asset_id or set(supplied[asset_id]) != set(BINDING_KEYS):
            raise ValueError('Invalid media binding')
        result[asset_id] = source
    for scene in scenes:
        fields = scene_fields(scene)
        if fields:
            _validate_start(fields, result[fields['media_asset_id']])
    return result


def staged_name(source):
    source = _binding(source)
    return 'media-' + source['id'] + source['extension']


def stage(root, uid, project, directory):
    """Copy only selected owned media; compare both metadata and all file bytes."""
    target = Path(directory).resolve()
    for asset_id, expected in bindings(project).items():
        metadata, original = _read(root, uid, asset_id)
        if _binding(metadata) != expected:
            raise ValueError('A selected media source changed; import it again and prepare a new render')
        destination = target / staged_name(expected)
        digest = hashlib.sha256()
        try:
            with original.open('rb') as src, destination.open('xb') as out:
                os.chmod(destination, 0o600)
                for block in iter(lambda: src.read(1024 * 1024), b''):
                    digest.update(block)
                    out.write(block)
            if digest.hexdigest() != expected['sha256'] or destination.stat().st_size != expected['bytes']:
                raise ValueError('A selected media source is damaged; import it again')
        except Exception:
            destination.unlink(missing_ok=True)
            raise


def render_source(project, scene, directory):
    source = bindings(project).get(scene.get('media_asset_id'))
    if source is None:
        raise ValueError('Selected media has not been resolved')
    filename = Path(directory) / staged_name(source)
    if filename.is_symlink() or not filename.is_file() or filename.stat().st_size != source['bytes']:
        raise ValueError('Selected media is missing from the render attempt')
    digest = hashlib.sha256()
    with filename.open('rb') as uploaded:
        for block in iter(lambda: uploaded.read(1024 * 1024), b''):
            digest.update(block)
    if digest.hexdigest() != source['sha256']:
        raise ValueError('Selected media failed its render integrity check')
    return source, filename


def receipt(project, scene, frames):
    fields = scene_fields(scene)
    if not fields:
        return None
    source = bindings(project)[fields['media_asset_id']]
    seconds = frames / 30
    # The source is normalized to the 30fps scene clock; a sub-frame end can
    # round by one frame. This value states the planned terminal hold, not a
    # fabricated measurement of motion content.
    remaining = max(0.0, source['duration'] - fields['media_start'])
    hold = max(0.0, seconds - remaining) if source['kind'] == 'video' else 0.0
    return {'id': source['id'], 'sha256': source['sha256'], 'kind': source['kind'],
            'fit': fields['media_fit'], 'start_seconds': fields['media_start'],
            'source_duration_seconds': source['duration'], 'source_audio': 'muted',
            'end_behavior': 'freeze_last_frame' if source['kind'] == 'video' else 'hold_image',
            'planned_frozen_tail_seconds': round(hold, 6),
            'palette_scope': 'overlay_and_letterbox', 'semantic_match_verified': False}


def ffmpeg_source(source, filename, scene):
    """Local-only FFmpeg input and fit filter; never loop source video/audio."""
    kind = source['kind']
    input_args = _input(filename, source['extension'])
    if kind == 'image':
        input_args = ['-loop', '1', '-framerate', '30', *input_args]
        clock = 'setpts=PTS-STARTPTS,fps=30'
    else:
        clock = 'trim=start=' + format(scene.get('media_start', 0.0), '.9f') + ',setpts=PTS-STARTPTS,fps=30'
    fit = scene.get('media_fit', 'cover')
    scale = ('scale=1080:1920:force_original_aspect_ratio=increase,crop=1080:1920'
             if fit == 'cover' else 'scale=1080:1920:force_original_aspect_ratio=decrease')
    return input_args, clock + ',' + scale
