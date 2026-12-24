"""Durable, revision-checked Studio authoring documents.

Drafts are unfinished authoring state, never render receipts or authorization.
They deliberately allow an empty script, blank scenes, a missing target and a
script that does not yet match its scene cards. Render submission still passes
through projects.validate. Only documented authoring fields may be stored.

The gateway supplies a live workspace-scoped connection factory for reads and
writes. In particular, save_draft must receive scope('content.write'), whose
authorization shares the database mutation lock with membership changes.
"""
from __future__ import annotations

import json
import math
import re
import time
import unicodedata
import uuid

from duration_policy import MAX_SCENES, MAX_SCENE_CHARS, MAX_SCRIPT_CHARS, MAX_VIDEO_SECONDS


MAX_DRAFTS = 200
MAX_DOCUMENT_BYTES = 128 * 1024
MAX_REVISION = 2_147_483_647
_ID = re.compile(r'[0-9a-f]{32}\Z')
_SETTINGS_DEFAULTS = {
    'title': 'Untitled project', 'script': '', 'target_seconds': 30,
    'pacing_mode': 'natural', 'style': 'cinematic', 'transition': 'fade',
    'language': 'en', 'reference_style': '', 'voice_provider': 'offline',
    'voice_gender': 'female', 'voice_name': '', 'speed': 0, 'alignment': 'native',
    'caption_mode': 'plain', 'voice_volume': 1, 'music_volume': 1,
    'music': True, 'sfx': True,
    'aspect_ratio': '9:16', 'music_mood': 'cinematic',
}
_CHOICES = {
    'pacing_mode': ('exact', 'natural'),
    'style': ('cinematic', 'minimal', 'neon', 'bold'),
    'transition': ('fade', 'slide', 'zoom'),
    'language': ('en', 'bn'), 'voice_provider': ('offline', 'edge'),
    'voice_gender': ('female', 'male'), 'alignment': ('native', 'whisper'),
    'caption_mode': ('karaoke', 'plain', 'off'),
    'aspect_ratio': ('9:16', '16:9', '21:9', '1:1', '4:5'),
    'music_mood': ('cinematic', 'epic', 'upbeat', 'lofi', 'corporate', 'documentary'),
    'voice_name': ('', 'en-US-JennyNeural', 'en-US-AriaNeural', 'en-US-EmmaNeural',
                   'en-US-GuyNeural', 'en-US-AndrewNeural', 'en-GB-SoniaNeural',
                   'bn-BD-NabanitaNeural', 'bn-BD-PradeepNeural',
                   'bn-IN-TanishaaNeural', 'bn-IN-BashkarNeural'),
}
_SCENE_FIELDS = {
    'narration', 'duration', 'transition', 'visual', 'visual_kind', 'headline',
    'style_recipe_id', 'style_recipe_mode', 'media_asset_id', 'media_fit', 'media_start',
}
_VISUAL_KINDS = ('auto', 'idea', 'workflow', 'model', 'voice', 'video',
                 'publishing', 'analytics', 'education', 'nature', 'typography')
_COLUMNS = 'id,title,revision,data_json,created_at,updated_at'


class ConflictError(ValueError):
    """The stored version changed; the caller's document has not been saved."""


class NotFoundError(ValueError):
    """Missing and inaccessible draft IDs have the same public result."""


def _identifier(value):
    if not isinstance(value, str) or not _ID.fullmatch(value):
        raise ValueError('Invalid draft or workspace identifier')
    return value


def _object(value, allowed, label):
    if not isinstance(value, dict) or any(key not in allowed for key in value):
        raise ValueError(label + ' must be an object containing only supported authoring fields')
    return value


def _text(value, maximum, label, *, multiline=False):
    if not isinstance(value, str) or len(value) > maximum:
        raise ValueError(label + ' must be text of at most ' + str(maximum) + ' characters')
    permitted = '\n\r\t' if multiline else ''
    if any(unicodedata.category(char) in ('Cc', 'Cs') and char not in permitted
           for char in value):
        raise ValueError(label + ' contains unsupported control characters')
    return value


def _number(value, minimum, maximum, label, *, integer=False):
    if (isinstance(value, bool) or not isinstance(value, (int, float))
            or not minimum <= value <= maximum or not math.isfinite(value)
            or integer and int(value) != value):
        raise ValueError(label + ' must be ' + ('an integer' if integer else 'a finite number')
                         + ' from ' + str(minimum) + ' to ' + str(maximum))
    return int(value) if integer else value


def _choice(value, choices, label):
    if not isinstance(value, str) or value not in choices:
        raise ValueError('Unsupported ' + label)
    return value


def canonical_document(value):
    """Return a new bounded document, retaining unfinished authored text.

    This is a storage contract, not a statement that the document is renderable.
    In particular, scene minima may temporarily exceed the chosen target.
    """
    document = _object(value, {'settings', 'scenes'}, 'Draft document')
    supplied = _object(document.get('settings', {}), set(_SETTINGS_DEFAULTS), 'Draft settings')
    settings = dict(_SETTINGS_DEFAULTS, **supplied)
    settings['title'] = _text(settings['title'], 100, 'Project title')
    settings['script'] = _text(settings['script'], MAX_SCRIPT_CHARS, 'Script', multiline=True)
    target = settings['target_seconds']
    if target is None or target == '' and isinstance(target, str):
        settings['target_seconds'] = None
    else:
        # Match project targets exactly: numeric strings and 30.0 are not ints.
        if type(target) is not int:
            raise ValueError('Target duration must be blank or an integer from 1 to 240 seconds')
        settings['target_seconds'] = _number(target, 1, MAX_VIDEO_SECONDS, 'Target duration', integer=True)
    for key, choices in _CHOICES.items():
        settings[key] = _choice(settings[key], choices, key.replace('_', ' '))
    for key in ('voice_volume', 'music_volume'):
        settings[key] = _number(settings[key], 0, 2, key.replace('_', ' '))
    settings['speed'] = _number(settings['speed'], -30, 30, 'Speaking speed', integer=True)
    for key in ('music', 'sfx'):
        if type(settings[key]) is not bool:
            raise ValueError(key + ' must be true or false')
    reference = settings['reference_style']
    if reference != '':
        _identifier(reference)

    supplied_scenes = document.get('scenes', [])
    if not isinstance(supplied_scenes, list) or len(supplied_scenes) > MAX_SCENES:
        raise ValueError('A draft may contain up to 40 scene objects')
    scenes = []
    for supplied_scene in supplied_scenes:
        source = _object(supplied_scene, _SCENE_FIELDS, 'Draft scene')
        duration = source.get('duration', 0)
        if duration is None or duration == '' and isinstance(duration, str):
            duration = 0
        scene = {
            'narration': _text(source.get('narration', ''), MAX_SCENE_CHARS, 'Scene narration', multiline=True),
            'duration': _number(duration, 0, MAX_VIDEO_SECONDS, 'Scene minimum duration'),
            'transition': _choice(source.get('transition', settings['transition']), _CHOICES['transition'], 'scene transition'),
            'visual': _choice(source.get('visual', 'orbit'), ('orbit', 'grid', 'pulse', 'cube3d', 'torus3d'), 'scene visual'),
        }
        if 'visual_kind' in source:
            scene['visual_kind'] = _choice(source['visual_kind'], _VISUAL_KINDS, 'visual subject')
        if 'headline' in source:
            scene['headline'] = _text(source['headline'], 72, 'Scene headline')
        if 'style_recipe_id' in source:
            selected = source['style_recipe_id']
            if type(selected) is not int or not 1 <= selected <= 630:
                raise ValueError('Style recipe ID must be an integer from 1 to 630')
            scene['style_recipe_id'] = selected
            scene['style_recipe_mode'] = _choice(source.get('style_recipe_mode', 'reference'), ('reference', 'palette'), 'style recipe mode')
        elif 'style_recipe_mode' in source:
            raise ValueError('Choose a style recipe before its selection mode')
        if 'media_asset_id' in source:
            asset = source['media_asset_id']
            if asset != '':
                _identifier(asset)
            scene['media_asset_id'] = asset
        if 'media_fit' in source:
            scene['media_fit'] = _choice(source['media_fit'], ('cover', 'contain'), 'media fit')
        if 'media_start' in source:
            scene['media_start'] = _number(source['media_start'], 0, MAX_VIDEO_SECONDS, 'Media start')
        scenes.append(scene)
    result = {'settings': settings, 'scenes': scenes}
    # The strict schema rejects credentials, generated receipts and arbitrary
    # nested objects. This byte cap also bounds multibyte storage independently.
    encoded = json.dumps(result, ensure_ascii=False, allow_nan=False, sort_keys=True,
                         separators=(',', ':')).encode('utf-8')
    if len(encoded) > MAX_DOCUMENT_BYTES:
        raise ValueError('Draft document is too large to save')
    return result


def initialize(db):
    with db() as connection:
        connection.execute('BEGIN IMMEDIATE')
        connection.execute('''CREATE TABLE IF NOT EXISTS studio_drafts(
            id TEXT PRIMARY KEY, uid TEXT NOT NULL, title TEXT NOT NULL,
            revision INTEGER NOT NULL CHECK(revision>=1), data_json TEXT NOT NULL,
            created_at INTEGER NOT NULL, updated_at INTEGER NOT NULL
        )''')
        connection.execute('CREATE INDEX IF NOT EXISTS studio_drafts_workspace ON studio_drafts(uid,updated_at,id)')


def _public(row, *, summary=False):
    document = json.loads(row[3])
    result = {'id': row[0], 'title': row[1], 'revision': row[2],
              'created_at': row[4], 'updated_at': row[5]}
    if summary:
        result['scene_count'] = len(document['scenes'])
    else:
        result['document'] = document
    return result


def list_drafts(db, uid):
    _identifier(uid)
    with db() as connection:
        rows = connection.execute('SELECT ' + _COLUMNS + ''' FROM studio_drafts
            WHERE uid=? ORDER BY updated_at DESC,id DESC LIMIT ?''', (uid, MAX_DRAFTS)).fetchall()
    return [_public(row, summary=True) for row in rows]


def get_draft(db, uid, draft_id):
    _identifier(uid)
    _identifier(draft_id)
    with db() as connection:
        row = connection.execute('SELECT ' + _COLUMNS + ' FROM studio_drafts WHERE uid=? AND id=?',
                                 (uid, draft_id)).fetchone()
    if row is None:
        raise NotFoundError('Draft not found in this workspace')
    return _public(row)


def save_draft(db, uid, body):
    """Create or replace one draft atomically; never overwrite a stale version."""
    _identifier(uid)
    body = _object(body, {'id', 'expected_revision', 'document', 'title'}, 'Draft request')
    if 'document' not in body:
        raise ValueError('A draft document is required')
    document = canonical_document(body['document'])
    if 'title' in body:
        document['settings']['title'] = _text(body['title'], 100, 'Project title')
    title = document['settings']['title'].strip() or 'Untitled project'
    encoded = json.dumps(document, ensure_ascii=False, allow_nan=False, sort_keys=True,
                         separators=(',', ':'))
    draft_id = body.get('id')
    if draft_id is not None:
        _identifier(draft_id)
        revision = body.get('expected_revision')
        if type(revision) is not int or not 1 <= revision < MAX_REVISION:
            raise ValueError('An existing draft requires its positive expected_revision')
    elif 'expected_revision' in body and (type(body['expected_revision']) is not int or body['expected_revision'] != 0):
        raise ValueError('A new draft has no previous revision; omit expected_revision or use 0')
    now = int(time.time())
    with db() as connection:
        connection.execute('BEGIN IMMEDIATE')
        if draft_id is None:
            count = connection.execute('SELECT COUNT(*) FROM studio_drafts WHERE uid=?', (uid,)).fetchone()[0]
            if count >= MAX_DRAFTS:
                raise ValueError('This workspace has 200 saved drafts; update an existing draft')
            draft_id = uuid.uuid4().hex
            connection.execute('''INSERT INTO studio_drafts
                (id,uid,title,revision,data_json,created_at,updated_at) VALUES(?,?,?,1,?,?,?)''',
                (draft_id, uid, title, encoded, now, now))
        else:
            existing = connection.execute('SELECT revision FROM studio_drafts WHERE uid=? AND id=?',
                                          (uid, draft_id)).fetchone()
            if existing is None:
                raise NotFoundError('Draft not found in this workspace')
            if existing[0] != revision:
                raise ConflictError('This draft changed in another tab or session. Your edits were not saved. Load the current version or save a new draft.')
            changed = connection.execute('''UPDATE studio_drafts SET title=?,revision=revision+1,data_json=?,updated_at=?
                WHERE uid=? AND id=? AND revision=?''', (title, encoded, now, uid, draft_id, revision))
            if changed.rowcount != 1:
                raise ConflictError('This draft changed while saving. Your edits were not saved.')
        row = connection.execute('SELECT ' + _COLUMNS + ' FROM studio_drafts WHERE uid=? AND id=?',
                                 (uid, draft_id)).fetchone()
    return _public(row)
