"""Durable, credit-aware render queue shared by gateway and worker processes.

SQLite serializes short write transactions; PostgreSQL uses the database adapter's
transaction lock. A lease token fences every heartbeat, completion and failure.
Database job state is authoritative; callers must gate asset access on ``ready``.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import re
import secrets
import shutil
import socket
import time
import uuid
from decimal import Decimal, ROUND_CEILING
from pathlib import Path

import billing
import timeline
from duration_policy import (FPS, MAX_SCENES, MAX_VIDEO_SECONDS, normalized_text,
                             validate_pacing_mode, validate_scenes, validate_speed, validate_target)

COLUMNS = (
    'id', 'uid', 'spec', 'status', 'progress', 'attempts', 'max_attempts',
    'lease_token', 'lease_until', 'worker_id', 'error', 'created', 'updated',
    'cost', 'bill_key', 'result', 'request_key', 'request_hash',
)
SELECT = ','.join(COLUMNS)
ACTIVE = ('queued', 'rendering')
FINAL = ('ready', 'failed', 'cancelled')
ASSETS = ('video.mp4', 'captions.srt', 'scene-manifest.json')
TIMING_FIELDS = ('actual_durations', 'duration', 'target_seconds', 'actual_frames',
                 'fps', 'narration_seconds', 'timing_mode', 'container_duration',
                 'pacing_mode', 'added_hold_seconds', 'unused_target_seconds', 'scene_timing')
PRESENTATION_FIELDS = ('visual_sync',)
MEASURED_FIELDS = tuple(key for key in TIMING_FIELDS if key not in ('target_seconds', 'pacing_mode')) + PRESENTATION_FIELDS


def _now(now=None):
    return int(time.time()) if now is None else int(now)


def _lease_seconds(value=None):
    seconds = int(value if value is not None else os.getenv('RENDER_LEASE_SECONDS', '60'))
    if not 10 <= seconds <= 3600:
        raise ValueError('Render lease must be between 10 and 3600 seconds')
    return seconds


def init(db):
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        c.execute('''CREATE TABLE IF NOT EXISTS render_jobs(
            id TEXT PRIMARY KEY, uid TEXT NOT NULL, spec TEXT NOT NULL,
            status TEXT NOT NULL, progress INTEGER NOT NULL,
            attempts INTEGER NOT NULL, max_attempts INTEGER NOT NULL,
            lease_token TEXT NOT NULL, lease_until INTEGER NOT NULL,
            worker_id TEXT NOT NULL, error TEXT NOT NULL,
            created INTEGER NOT NULL, updated INTEGER NOT NULL,
            cost INTEGER NOT NULL, bill_key TEXT NOT NULL, result TEXT NOT NULL,
            request_key TEXT, request_hash TEXT NOT NULL,
            UNIQUE(uid,request_key),
            CHECK(status IN ('queued','rendering','ready','failed','cancelled')),
            CHECK(cost > 0), CHECK(progress >= 0 AND progress <= 100)
        )''')
        c.execute('CREATE INDEX IF NOT EXISTS render_jobs_ready_idx ON render_jobs(status,created)')
        c.execute('CREATE INDEX IF NOT EXISTS render_jobs_user_idx ON render_jobs(uid,created)')
        c.execute('''CREATE TABLE IF NOT EXISTS render_workers(
            id TEXT PRIMARY KEY, hostname TEXT NOT NULL, pid INTEGER NOT NULL,
            started INTEGER NOT NULL, last_seen INTEGER NOT NULL, job_id TEXT NOT NULL
        )''')


def _canonical_project(project):
    """Validate timing even for callers that bypass the HTTP project service."""
    if not isinstance(project, dict):
        raise ValueError('Project must be a JSON object')
    result = dict(project)
    scenes = validate_scenes(result.get('scenes'))
    target = validate_target(result.get('target_seconds'))
    pacing_mode = validate_pacing_mode(result.get('pacing_mode', 'exact'), target)
    speed = validate_speed(result.get('speed', 0))
    board = result.get('storyboard', [])
    if (not isinstance(board, list) or len(board) > len(scenes)
            or any(not isinstance(scene, dict) for scene in board)):
        raise ValueError('Storyboard must match the canonical narration scenes')
    for index, scene in enumerate(board):
        if 'narration' in scene and (not isinstance(scene['narration'], str)
                or normalized_text(scene['narration']) != normalized_text(scenes[index])):
            raise ValueError('Storyboard narration does not match the queued scene')
    transition = result.get('transition', 'fade')
    board = [dict({'transition': transition}, **scene) for scene in board]
    board.extend({'transition': transition} for _ in range(len(scenes) - len(board)))
    result.update(scenes=scenes, target_seconds=target, pacing_mode=pacing_mode, speed=speed,
                  storyboard=timeline.validate(board, len(scenes), target_seconds=target))
    from studio_media import bindings
    selected_media = bindings(result)
    if selected_media:
        result['media_assets'] = selected_media
    else:
        result.pop('media_assets', None)
    return result


def credit_cost(project):
    """Fixed quote: one credit per scene, plus one for each procedural 3D scene."""
    project = _canonical_project(project)
    return len(project['scenes']) + sum(timeline.uses_3d(scene) for scene in project['storyboard'])


def _dict(row):
    return dict(zip(COLUMNS, row)) if row else None


def _public(row):
    if row is None:
        return None
    p = json.loads(row['spec'])
    p.setdefault('pacing_mode', 'exact')
    result = json.loads(row['result'])
    for key in (*TIMING_FIELDS, *PRESENTATION_FIELDS, 'output_resolution', 'artifact_bytes'):
        if key in result:
            p[key] = result[key]
    p.update(
        id=row['id'], status=row['status'], progress=row['progress'],
        attempts=row['attempts'], max_attempts=row['max_attempts'],
        created=row['created'], updated=row['updated'], credit_cost=row['cost'],
        error=row['error'], cost=row['cost'],
    )
    return p


def _request_hash(project):
    spec = {k: v for k, v in project.items()
            if k not in ('id', 'status', 'progress', 'created', 'updated', 'error',
                         'actual_durations', 'duration', 'actual_frames', 'fps',
                         'narration_seconds', 'timing_mode', 'container_duration',
                         'added_hold_seconds', 'unused_target_seconds', 'scene_timing',
                         'output_resolution', 'artifact_bytes', 'credit_cost', 'batch_id',
                         *PRESENTATION_FIELDS)}
    return hashlib.sha256(json.dumps(spec, sort_keys=True, separators=(',', ':')).encode()).hexdigest()


def enqueue(c, uid, project_dict, idempotency_key=None):
    """Reserve and enqueue in caller's write transaction; batch failures roll back."""
    project = _canonical_project(project_dict)
    pid = project.get('id') or uuid.uuid4().hex
    if not re.fullmatch(r'[0-9a-f]{32}', pid):
        raise ValueError('Invalid project identifier')
    if idempotency_key is not None:
        if not isinstance(idempotency_key, str) or not re.fullmatch(r'[A-Za-z0-9._:-]{1,160}', idempotency_key):
            raise ValueError('Invalid idempotency key')
    fingerprint = _request_hash(project)
    if idempotency_key:
        existing = _dict(c.execute(
            'SELECT '+SELECT+' FROM render_jobs WHERE uid=? AND request_key=?',
            (uid, idempotency_key),
        ).fetchone())
        if existing:
            # Old requests predate explicit target=None and padded storyboard
            # defaults. Compare their canonical content before rejecting a
            # replay; a changed explicit target remains a different request.
            if (existing['request_hash'] != fingerprint
                    and _request_hash(_canonical_project(json.loads(existing['spec']))) != fingerprint):
                raise ValueError('Idempotency key already used for another render request')
            return _public(existing)
    billing_uid = _check_active_limit(c, uid)
    cost = credit_cost(project)
    project.update(id=pid)
    for k in ('status', 'progress', 'created', 'updated', 'error', 'credit_cost',
              'output_resolution', 'artifact_bytes', *MEASURED_FIELDS):
        project.pop(k, None)
    now = _now()
    limit = int(os.getenv('RENDER_MAX_ATTEMPTS', '3'))
    if not 1 <= limit <= 10:
        raise ValueError('Render attempt limit must be 1-10')
    bill_key = 'render:' + pid + ':' + uuid.uuid4().hex
    billing.reserve(c, billing_uid, bill_key, cost)
    values = (pid, uid, json.dumps(project), 'queued', 0, 0, limit, '', 0,
              '', '', now, now, cost, bill_key, '{}', idempotency_key, fingerprint)
    c.execute('INSERT INTO render_jobs('+SELECT+') VALUES('+','.join('?' for _ in COLUMNS)+')', values)
    return _public(_dict(values))


def _check_active_limit(c, uid):
    # One owner's personal and team workspaces share both balance and quota.
    # Counting only uid here would allow unlimited capacity by creating teams.
    billing_uid = billing.workspace_owner(c, uid)
    plan = billing.plan_for(c, billing_uid)
    limit = billing.PLANS[plan]['active_jobs']
    active = c.execute("""SELECT count(*) FROM render_jobs j
        LEFT JOIN billing_workspaces w ON w.workspace=j.uid
        WHERE COALESCE(w.billing_uid,j.uid)=? AND j.status IN ('queued','rendering')""",
        (billing_uid,)).fetchone()[0]
    if active >= limit:
        raise ValueError('Active render limit reached for '+billing.PLANS[plan]['name']+' plan ('+str(limit)+')')
    return billing_uid


def get_job(db, uid, job_id):
    with db() as c:
        return _public(_dict(c.execute(
            'SELECT '+SELECT+' FROM render_jobs WHERE uid=? AND id=?', (uid, job_id),
        ).fetchone()))


def list_jobs(db, uid):
    with db() as c:
        return [_public(_dict(r)) for r in c.execute(
            'SELECT '+SELECT+' FROM render_jobs WHERE uid=? ORDER BY created DESC,id DESC', (uid,),
        ).fetchall()]


def _recover_expired(c, now):
    expired = c.execute(
        "SELECT id,attempts,max_attempts,bill_key FROM render_jobs WHERE status='rendering' AND lease_until<=?",
        (now,),
    ).fetchall()
    for jid, attempts, max_attempts, bill_key in expired:
        exhausted = attempts >= max_attempts
        if exhausted:
            billing.release(c, bill_key)
        c.execute('''UPDATE render_jobs SET status=?,progress=0,lease_token='',lease_until=0,
                     worker_id='',error=?,updated=? WHERE id=? AND status='rendering' AND lease_until<=?''',
                  ('failed' if exhausted else 'queued',
                   'Worker lease expired; attempt limit reached. Reserved credits released.' if exhausted else
                   'Worker lease expired; queued for recovery.', now, jid, now))
    return len(expired)


def recover(db, now=None):
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        return _recover_expired(c, _now(now))


def worker_ping(db, worker_id, job_id='', now=None):
    if not isinstance(worker_id, str) or not 1 <= len(worker_id) <= 160:
        raise ValueError('Invalid worker identifier')
    at = _now(now)
    with db() as c:
        c.execute('''INSERT INTO render_workers(id,hostname,pid,started,last_seen,job_id)
                     VALUES(?,?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET
                     last_seen=excluded.last_seen,job_id=excluded.job_id,
                     hostname=excluded.hostname,pid=excluded.pid''',
                  (worker_id, socket.gethostname(), os.getpid(), at, at, job_id))


def claim(db, worker_id, lease_seconds=None, now=None):
    lease = _lease_seconds(lease_seconds)
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        at = _now(now)
        _recover_expired(c, at)
        row = _dict(c.execute(
            "SELECT "+SELECT+" FROM render_jobs WHERE status='queued' ORDER BY created,id LIMIT 1",
        ).fetchone())
        if not row:
            return None
        token = secrets.token_hex(16)
        c.execute('''UPDATE render_jobs SET status='rendering',progress=0,attempts=attempts+1,
                     lease_token=?,lease_until=?,worker_id=?,error='',updated=?
                     WHERE id=? AND status='queued' ''',
                  (token, at+lease, worker_id, at, row['id']))
        row.update(status='rendering', progress=0, attempts=row['attempts']+1,
                   lease_token=token, lease_until=at+lease, worker_id=worker_id, error='', updated=at)
        row['spec'] = json.loads(row['spec'])
        row['result'] = json.loads(row['result'])
        return row


def _owned(c, job_id, token, at):
    return _dict(c.execute(
        'SELECT '+SELECT+" FROM render_jobs WHERE id=? AND status='rendering' AND lease_token=? AND lease_until>?",
        (job_id, token, at),
    ).fetchone())


def heartbeat(db, job_id, lease_token, progress=None, lease_seconds=None, now=None):
    lease = _lease_seconds(lease_seconds)
    if progress is not None and (isinstance(progress, bool) or not isinstance(progress, int) or not 0 <= progress <= 99):
        raise ValueError('Progress must be an integer between zero and 99')
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        at = _now(now)
        row = _owned(c, job_id, lease_token, at)
        if row is None:
            return False
        c.execute('UPDATE render_jobs SET lease_until=?,progress=?,updated=? WHERE id=?',
                  (at+lease, max(row['progress'], progress if progress is not None else 0), at, job_id))
        c.execute('UPDATE render_workers SET last_seen=?,job_id=? WHERE id=?', (at, job_id, row['worker_id']))
        return True


def _state_root(value=None):
    return Path(value if value is not None else os.getenv('STUDIO_STATE', str(Path(__file__).parent/'state'))).resolve()


def attempt_directory(state_root, uid, job_id, token):
    for value in (uid, job_id, token):
        if not re.fullmatch(r'[0-9a-f]{32}', value):
            raise ValueError('Invalid render storage identifier')
    return _state_root(state_root)/uid/'projects'/job_id/('attempt-'+token)


def _atomic_json(path, data):
    tmp = path.with_name(path.name+'.'+uuid.uuid4().hex+'.tmp')
    try:
        with tmp.open('w', encoding='utf-8') as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        tmp.replace(path)
    finally:
        tmp.unlink(missing_ok=True)


def _duration_result(project, result):
    """Fence old worker receipts before publishing files or charging credits.

    Older exact/automatic receipts remain readable. Natural jobs and receipts
    containing v2.3 measurements must provide the complete, internally
    consistent report. The queue checks it independently of engine allocation.
    """
    if not isinstance(result, dict):
        raise ValueError('Render result must be an object')
    target = validate_target(project.get('target_seconds'))
    mode = validate_pacing_mode(project.get('pacing_mode', 'exact'), target)
    limit = target if target is not None else MAX_VIDEO_SECONDS
    exact_target = target is not None and mode == 'exact'
    scene_count = len(project['scenes'])
    if not 1 <= scene_count <= MAX_SCENES:
        raise ValueError('Rendered scenes must match the script')
    def seconds(value, allow_zero=False):
        if (isinstance(value, bool) or not isinstance(value, (int, float))
                or not 0 <= value <= MAX_VIDEO_SECONDS or not math.isfinite(value)
                or (not allow_zero and value == 0)):
            raise ValueError('Rendered duration must be finite and at most 240 seconds')
        return value
    reported = None
    if 'duration' in result:
        reported = seconds(result['duration'])
        if reported > limit or (exact_target and abs(reported - target) > 0.000001):
            raise ValueError('Rendered duration does not match the selected target')
    durations = None
    if 'actual_durations' in result:
        durations = result['actual_durations']
        if not isinstance(durations, list) or len(durations) != scene_count:
            raise ValueError('Rendered scene durations do not match the script')
        total = math.fsum(seconds(value) for value in durations)
        if total > limit + 0.000001 or (reported is not None and abs(total - reported) > 0.000001):
            raise ValueError('Rendered scene durations exceed or disagree with the video limit')
        for duration, scene in zip(durations, project.get('storyboard', [])):
            if duration + 0.000001 < scene.get('duration', 0):
                raise ValueError('Rendered scene is shorter than its manual minimum')
        reported = total if reported is None else reported
    if reported is None:
        raise ValueError('Render result is missing measured duration')
    if reported > limit + 0.000001 or (exact_target and abs(reported - target) > 0.000001):
        raise ValueError('Rendered duration does not match the selected target')
    if mode == 'natural' and reported < 1:
        raise ValueError('Natural narration video must be at least one second')
    if 'target_seconds' in result and validate_target(result['target_seconds']) != target:
        raise ValueError('Render result belongs to a different target duration')
    if 'pacing_mode' in result and validate_pacing_mode(result['pacing_mode'], target) != mode:
        raise ValueError('Render result belongs to a different pacing mode')
    if 'actual_frames' in result:
        frames = result['actual_frames']
        if (type(frames) is not int or not 1 <= frames <= MAX_VIDEO_SECONDS * FPS
                or abs(frames / FPS - reported) > 0.000001
                or frames > limit * FPS or (exact_target and frames != target * FPS)
                or (mode == 'natural' and frames < FPS)):
            raise ValueError('Rendered frame count does not match the video duration')
    if 'fps' in result and (type(result['fps']) is not int or result['fps'] != FPS):
        raise ValueError('Render result must use 30 frames per second')
    if 'container_duration' in result:
        container = seconds(result['container_duration'])
        if container > limit or abs(container - reported) > 0.001001:
            raise ValueError('Rendered container duration does not match video timing')
    if 'narration_seconds' in result:
        if seconds(result['narration_seconds']) > reported:
            raise ValueError('Narration does not fit the rendered video')
    expected_timing = 'natural' if mode == 'natural' else ('target' if target is not None else 'auto')
    if 'timing_mode' in result and result['timing_mode'] != expected_timing:
        raise ValueError('Render result has an inconsistent timing mode')
    measured = ('pacing_mode', 'added_hold_seconds', 'unused_target_seconds', 'scene_timing')
    if mode != 'natural' and not any(key in result for key in measured):
        return  # Compatible old exact or automatic receipt.
    if any(key not in result for key in TIMING_FIELDS):
        raise ValueError('Render result is missing its complete pacing measurements')
    tolerance = max(0.000002, scene_count * 0.000001)
    hold = seconds(result['added_hold_seconds'], allow_zero=True)
    narration = seconds(result['narration_seconds'])
    if abs(narration + hold - reported) > tolerance:
        raise ValueError('Measured narration and added holds do not total the video duration')
    unused = result['unused_target_seconds']
    if target is None:
        if unused is not None:
            raise ValueError('Automatic timing must not report unused target seconds')
    elif abs(seconds(unused, allow_zero=True) - (target - reported)) > 0.000002:
        raise ValueError('Unused target seconds disagree with the selected limit')
    rows = result['scene_timing']
    if not isinstance(rows, list) or len(rows) != scene_count:
        raise ValueError('Measured scene timing must match every narration scene')
    row_frames, row_narration, row_holds = [], [], []
    tail = .1 if exact_target else .55
    for index, row in enumerate(rows):
        if not isinstance(row, dict) or type(row.get('scene')) is not int or row['scene'] != index + 1:
            raise ValueError('Measured scenes must be in narration order')
        frames = row.get('frames')
        if type(frames) is not int or not 1 <= frames <= MAX_VIDEO_SECONDS * FPS:
            raise ValueError('Measured scene frames must be positive integers')
        duration = seconds(row.get('duration'))
        speech = seconds(row.get('narration_seconds'))
        added = seconds(row.get('added_hold_seconds'), allow_zero=True)
        if (abs(duration - frames / FPS) > 0.000001
                or abs(duration - durations[index]) > 0.000001
                or abs(speech + added - duration) > 0.000002
                or added + 0.000002 < tail):
            raise ValueError('Measured scene narration, holds and frames disagree')
        row_frames.append(frames)
        row_narration.append(speech)
        row_holds.append(added)
    if (sum(row_frames) != result['actual_frames']
            or abs(math.fsum(row_narration) - narration) > tolerance
            or abs(math.fsum(row_holds) - hold) > tolerance):
        raise ValueError('Measured scene totals disagree with the video totals')
    if mode == 'natural' and len(project.get('storyboard', [])) == scene_count:
        # Natural mode may not silently behave like an exact padded target.
        # The tiny frame tolerance accounts for six-decimal speech receipts;
        # it is less than one audio sample at the renderer's 48 kHz rate.
        required = [max(math.ceil((speech + .55) * FPS - .00002),
                        int((Decimal(str(scene.get('duration', 0))) * FPS)
                            .to_integral_value(rounding=ROUND_CEILING)))
                    for speech, scene in zip(row_narration, project['storyboard'])]
        if sum(required) < FPS:
            required[-1] += FPS - sum(required)
        if required != row_frames:
            raise ValueError('Natural narration contains surplus frames beyond speech and scene minimums')


def complete(db, job_id, lease_token, result_dict, state_root=None, now=None):
    """Publish only a valid lease's files and capture its reservation once.

    Database state gates reads. The promotion runs under the write transaction;
    after a crash, files left by an uncommitted attempt remain inaccessible until
    a later accepted completion overwrites them.
    """
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        at = _now(now)
        row = _owned(c, job_id, lease_token, at)
        if row is None:
            return False
        attempt = attempt_directory(state_root, row['uid'], job_id, lease_token)
        supplied = Path(result_dict.get('attempt_dir', '')).resolve()
        if supplied != attempt or not attempt.is_dir() or attempt.is_symlink():
            raise ValueError('Invalid attempt output directory')
        artifact_bytes = {}
        for name in ASSETS:
            f = attempt/name
            if f.is_symlink() or not f.is_file():
                raise ValueError('Render output missing: '+name)
            artifact_bytes[name] = f.stat().st_size
        if not artifact_bytes['video.mp4']:
            raise ValueError('Render output is empty')
        p = _canonical_project(json.loads(row['spec']))
        _duration_result(p, result_dict)
        if any('style_recipe_id' in scene or 'media_asset_id' in scene for scene in p.get('storyboard', [])) and 'visual_sync' not in result_dict:
            raise ValueError('A render with selected style recipes or imported media requires a validated visual synchronization report')
        if 'visual_sync' in result_dict:
            from visual_sync import validate_report
            measured_project = {**p, **{key: result_dict[key] for key in TIMING_FIELDS if key in result_dict}}
            validate_report(result_dict['visual_sync'], measured_project)
        result = {key: result_dict[key] for key in (*TIMING_FIELDS, *PRESENTATION_FIELDS, 'output_resolution') if key in result_dict}
        result.update(attempt_dir=str(attempt), artifact_bytes=artifact_bytes)
        p.update({key: value for key, value in result.items() if key != 'attempt_dir'})
        p.update(status='ready', progress=100, credit_cost=row['cost'],
                 actual_durations=result.get('actual_durations', []), error='')
        for name in ASSETS:
            dest = attempt.parent/name
            temp = dest.with_name(name+'.'+lease_token+'.tmp')
            try:
                try:
                    os.link(attempt/name, temp)
                except OSError:
                    shutil.copyfile(attempt/name, temp)
                temp.replace(dest)
            finally:
                temp.unlink(missing_ok=True)
        _atomic_json(attempt.parent/'project.json', p)
        billing.capture(c, row['bill_key'])
        c.execute('''UPDATE render_jobs SET status='ready',progress=100,result=?,
                     lease_token='',lease_until=0,error='',updated=? WHERE id=?''',
                  (json.dumps(result), at, job_id))
        return True


def fail(db, job_id, lease_token, error, now=None):
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        at = _now(now)
        row = _owned(c, job_id, lease_token, at)
        if row is None:
            return False
        billing.release(c, row['bill_key'])
        c.execute('''UPDATE render_jobs SET status='failed',lease_token='',lease_until=0,
                     error=?,updated=? WHERE id=?''', (str(error)[:1200], at, job_id))
        return True


def cancel(db, uid, job_id):
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        row = _dict(c.execute('SELECT '+SELECT+' FROM render_jobs WHERE uid=? AND id=?', (uid, job_id)).fetchone())
        if row is None:
            raise ValueError('Render job unavailable')
        if row['status'] == 'cancelled':
            return _public(row)
        if row['status'] not in ACTIVE:
            raise ValueError('Only queued or rendering jobs can be cancelled')
        billing.release(c, row['bill_key'])
        at = _now()
        c.execute("UPDATE render_jobs SET status='cancelled',lease_token='',lease_until=0,error='',updated=? WHERE id=?", (at, job_id))
        row.update(status='cancelled', lease_token='', lease_until=0, error='', updated=at)
        return _public(row)


def retry(db, uid, job_id):
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        row = _dict(c.execute('SELECT '+SELECT+' FROM render_jobs WHERE uid=? AND id=?', (uid, job_id)).fetchone())
        if row is None or row['status'] not in ('failed', 'cancelled'):
            raise ValueError('Only failed or cancelled jobs can be retried')
        spec = _canonical_project(json.loads(row['spec']))
        if credit_cost(spec) != row['cost']:
            raise ValueError('Stored render quote no longer matches its scenes; create a new project')
        billing_uid = _check_active_limit(c, uid)
        bill_key = 'render:'+job_id+':'+uuid.uuid4().hex
        billing.reserve(c, billing_uid, bill_key, row['cost'])
        at = _now()
        c.execute('''UPDATE render_jobs SET status='queued',progress=0,attempts=0,
                     lease_token='',lease_until=0,worker_id='',error='',updated=?,bill_key=?,result='{}'
                     WHERE id=?''', (at, bill_key, job_id))
        row.update(status='queued', progress=0, attempts=0, lease_token='', lease_until=0,
                   worker_id='', error='', updated=at, bill_key=bill_key, result='{}')
        return _public(row)


def worker_departed(db, worker_id):
    with db() as c:
        c.execute("UPDATE render_workers SET last_seen=0,job_id='' WHERE id=?", (worker_id,))


def worker_status(db, now=None):
    at = _now(now)
    threshold = max(20, _lease_seconds()*2)
    with db() as c:
        rows = c.execute('SELECT id,hostname,pid,started,last_seen,job_id FROM render_workers ORDER BY id').fetchall()
    return [dict(id=r[0], hostname=r[1], pid=r[2], started=r[3], last_seen=r[4], job_id=r[5],
                 healthy=at-r[4] < threshold) for r in rows]


def summary(db):
    with db() as c:
        rows = c.execute('SELECT status,count(*) FROM render_jobs GROUP BY status').fetchall()
        oldest = c.execute("SELECT MIN(created) FROM render_jobs WHERE status='queued'").fetchone()[0]
    counts = dict.fromkeys((*ACTIVE, *FINAL), 0)
    counts.update(dict(rows))
    workers = worker_status(db)
    return dict(counts=counts, oldest_queued_at=oldest,
                healthy_workers=sum(w['healthy'] for w in workers), workers=workers)
