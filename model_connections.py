"""Workspace model configuration and a bounded, outbound-only inference bridge.

Browser services accept a raw database factory plus actor/workspace/session and
authorize through workspaces.scoped_db. Provider calls and bridge waits never
hold its control-plane lock. Bridge leases are never automatically retried.
"""
from __future__ import annotations

import hashlib
import hmac
import contextlib
import json
import math
import os
import re
import secrets
import stat
import threading
import time
import uuid
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken

import database
import workspaces

MAX_CONNECTIONS = 16
MAX_MESSAGES = 16
MAX_MESSAGE_BYTES = 64 * 1024
MAX_OUTPUT_BYTES = 256 * 1024
MAX_MODELS = 500
MAX_ACTIVE_BRIDGE_JOBS = 4
BRIDGE_LEASE_SECONDS = 30
BRIDGE_ONLINE_SECONDS = 60
POLL_SECONDS = 2
_INFERENCE_SLOTS = threading.BoundedSemaphore(2)
COMPLETED_RETENTION_SECONDS = 24 * 3600
CONFIG_FIELDS = ('transport', 'adapter', 'base_url', 'model', 'max_output_tokens',
                 'timeout_seconds', 'json_mode', 'token_parameter', 'api_version',
                 'provider_workspace')
CONNECTION_COLUMNS = ('id', 'workspace', 'name', 'config', 'secret', 'revision',
                      'enabled', 'deleted', 'test', 'discovery', 'bridge_token_hash',
                      'bridge_token_expires', 'last_seen', 'worker_id', 'device',
                      'created', 'updated')
JOB_COLUMNS = ('id', 'workspace', 'connection_id', 'connection_revision',
               'route_revision', 'actor', 'session_hash', 'permission', 'request',
               'result', 'status', 'deadline', 'lease_token', 'lease_until',
               'worker_id', 'completion_hash', 'error_code', 'created', 'updated')
WORKER_ERRORS = {
    'inference_failed': 'The GPU worker could not complete inference. Retry explicitly after checking the worker.',
    'inference_timeout': 'GPU inference timed out and may already have run. No automatic retry was made.',
    'invalid_response': 'The GPU worker returned an invalid text response.',
    'model_mismatch': 'The GPU worker model does not match this connection.',
    'worker_stopping': 'The GPU worker stopped before returning a result. No automatic retry was made.',
}
ERRORS = {
    'invalid_input': 'Invalid model connection fields.',
    'invalid_revision': 'A current integer revision is required. Reload the model settings.',
    'connection_unavailable': 'This model connection is unavailable in the selected workspace.',
    'connection_changed': 'The model connection changed. Reload it before trying again.',
    'route_unset': 'Select a workspace Director model connection before generating.',
    'route_changed': 'The Director route changed. Reload the model selection before generating.',
    'encryption_unavailable': 'Model encryption is unavailable. Restore the original model key or configure MODEL_CONNECTION_KEY.',
    'secret_unreadable': 'The saved model credential or inference record cannot be read with this key and workspace.',
    'provider_failed': 'The model provider request failed and may already have run. Check the connection before retrying explicitly.',
    'model_busy': 'This API process already has two active model calls. Wait for a request to finish before retrying.',
    'invalid_response': 'The model provider returned an invalid or oversized text response.',
    'secret_echo': 'The model response contained a private credential and was not accepted.',
    'bridge_only': 'This action is available only for GPU bridge connections.',
    'direct_only': 'Model discovery is available for direct connections. Enter the bridge worker model manually.',
    'bridge_unauthorized': 'The GPU worker credential is invalid, expired or revoked.',
    'bridge_offline': 'The configured GPU worker is offline. Connect it before generating.',
    'bridge_worker_mismatch': 'The GPU worker model or adapter does not match this connection.',
    'bridge_worker_conflict': 'Another worker is currently active on this connection.',
    'bridge_busy': 'The workspace GPU inference queue is full. Wait for its active requests to finish.',
    'bridge_job_unavailable': 'This GPU inference job is unavailable for this worker.',
    'bridge_lease_lost': 'The GPU inference lease is no longer active. Do not repeat inference automatically.',
    'bridge_timeout': 'GPU inference timed out and may already have run. No automatic retry was made.',
    'bridge_revoked': 'The GPU connection or requesting authorization changed. Its inference result was not accepted.',
    'bridge_failed': 'GPU inference failed and may already have run. No automatic retry was made.',
}


class ModelConnectionError(ValueError):
    """Only fixed, credential-free service failures cross the HTTP boundary."""
    def __init__(self, code, *, status=400):
        import model_providers
        messages = {**model_providers.ModelProviderError.MESSAGES, **WORKER_ERRORS, **ERRORS}
        self.code = code if code in messages else 'provider_failed'
        self.status = status
        super().__init__(messages[self.code])


def _json(value):
    return json.dumps(value, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(',', ':'))


def _identifier(value):
    if not isinstance(value, str) or not re.fullmatch(r'[0-9a-f]{32}', value):
        raise ModelConnectionError('invalid_input')
    return value


def _integer(value, low, high, code='invalid_input'):
    if type(value) is not int or not low <= value <= high:
        raise ModelConnectionError(code)
    return value


def _revision(value, allow_zero=False):
    return _integer(value, 0 if allow_zero else 1, 2**53 - 1, 'invalid_revision')


def _text(value, maximum, *, empty=False):
    if (not isinstance(value, str) or len(value) > maximum or (not empty and not value.strip())
            or any(ord(char) < 32 or ord(char) == 127 for char in value)):
        raise ModelConnectionError('invalid_input')
    try:
        value.encode('utf-8')
    except UnicodeError:
        raise ModelConnectionError('invalid_input') from None
    return value.strip()


def _scope(db, actor, workspace, permission, session_hash):
    # A service caller cannot accidentally omit the account-session fence.
    if not isinstance(session_hash, str) or not re.fullmatch(r'[0-9a-f]{64}', session_hash):
        raise PermissionError('An active account session is required')
    return workspaces.scoped_db(db, actor, workspace, permission, session_hash=session_hash)


def init(db):
    """Add only feature tables; no existing account/render schemas change."""
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        c.executescript('''
            CREATE TABLE IF NOT EXISTS model_connections(
                id TEXT PRIMARY KEY, workspace TEXT NOT NULL REFERENCES studio_workspaces(id),
                name TEXT NOT NULL, config TEXT NOT NULL, secret BLOB NOT NULL,
                revision INTEGER NOT NULL, enabled INTEGER NOT NULL, deleted INTEGER NOT NULL,
                test TEXT NOT NULL, discovery TEXT NOT NULL,
                bridge_token_hash TEXT NOT NULL, bridge_token_expires BIGINT NOT NULL,
                last_seen DOUBLE PRECISION NOT NULL, worker_id TEXT NOT NULL, device TEXT NOT NULL,
                created DOUBLE PRECISION NOT NULL, updated DOUBLE PRECISION NOT NULL,
                CHECK(revision > 0), CHECK(enabled IN (0,1)), CHECK(deleted IN (0,1)));
            CREATE INDEX IF NOT EXISTS model_connections_workspace ON model_connections(workspace,deleted);
            CREATE INDEX IF NOT EXISTS model_connections_bridge_token ON model_connections(bridge_token_hash);
            CREATE TABLE IF NOT EXISTS model_routes(
                workspace TEXT PRIMARY KEY REFERENCES studio_workspaces(id),
                connection_id TEXT REFERENCES model_connections(id), revision INTEGER NOT NULL,
                updated DOUBLE PRECISION NOT NULL, CHECK(revision > 0));
            CREATE TABLE IF NOT EXISTS model_bridge_jobs(
                id TEXT PRIMARY KEY, workspace TEXT NOT NULL REFERENCES studio_workspaces(id),
                connection_id TEXT NOT NULL REFERENCES model_connections(id),
                connection_revision INTEGER NOT NULL, route_revision INTEGER,
                actor TEXT NOT NULL, session_hash TEXT NOT NULL, permission TEXT NOT NULL,
                request BLOB NOT NULL, result BLOB NOT NULL, status TEXT NOT NULL,
                deadline DOUBLE PRECISION NOT NULL, lease_token TEXT NOT NULL,
                lease_until DOUBLE PRECISION NOT NULL, worker_id TEXT NOT NULL,
                completion_hash TEXT NOT NULL, error_code TEXT NOT NULL,
                created DOUBLE PRECISION NOT NULL, updated DOUBLE PRECISION NOT NULL,
                CHECK(status IN ('queued','running','completed','failed')),
                CHECK(permission IN ('content.write','connections.write')));
            CREATE INDEX IF NOT EXISTS model_bridge_jobs_claim ON model_bridge_jobs(connection_id,status,created);
            CREATE INDEX IF NOT EXISTS model_bridge_jobs_workspace ON model_bridge_jobs(workspace,status)
        ''')


def _cipher(root=None, *, create=False):
    key = os.getenv('MODEL_CONNECTION_KEY', '')
    if key:
        try:
            return Fernet(key.encode('ascii'))
        except (ValueError, UnicodeError):
            raise ModelConnectionError('encryption_unavailable') from None
    if os.getenv('STUDIO_ENV', 'development').lower() == 'production':
        raise ModelConnectionError('encryption_unavailable')
    state = Path(root).resolve() if root is not None else database.state_root()
    path = state / 'model-connections.key'
    try:
        if create and not path.exists() and not path.is_symlink():
            state.mkdir(parents=True, exist_ok=True, mode=0o700)
            temporary = state / ('.model-key-' + secrets.token_hex(16))
            fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
            try:
                with os.fdopen(fd, 'wb') as stream:
                    stream.write(Fernet.generate_key())
                    stream.flush()
                    os.fsync(stream.fileno())
                try:
                    os.link(temporary, path)
                except FileExistsError:
                    pass
            finally:
                temporary.unlink(missing_ok=True)
        fd = os.open(path, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0))
        with os.fdopen(fd, 'rb') as stream:
            info = os.fstat(stream.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077:
                raise ValueError()
            return Fernet(stream.read(129))
    except (OSError, ValueError):
        raise ModelConnectionError('encryption_unavailable') from None


def _seal(cipher, purpose, workspace, connection, value, job=None):
    envelope = {'version': 1, 'purpose': purpose, 'workspace': workspace,
                'connection': connection, 'job': job, 'value': value}
    return cipher.encrypt(_json(envelope).encode())


def _open(root, blob, purpose, workspace, connection, job=None):
    try:
        envelope = json.loads(_cipher(root).decrypt(bytes(blob)))
        if (not isinstance(envelope, dict) or envelope.get('version') != 1
                or envelope.get('purpose') != purpose or envelope.get('workspace') != workspace
                or envelope.get('connection') != connection or envelope.get('job') != job):
            raise ValueError()
        return envelope['value']
    except ModelConnectionError:
        raise
    except (InvalidToken, ValueError, TypeError, KeyError, UnicodeError):
        raise ModelConnectionError('secret_unreadable') from None


def _connection(c, workspace, identifier, *, include_deleted=False):
    _identifier(identifier)
    row = c.execute('SELECT ' + ','.join(CONNECTION_COLUMNS) +
                    ' FROM model_connections WHERE workspace=? AND id=?', (workspace, identifier)).fetchone()
    if not row or (row[7] and not include_deleted):
        raise ModelConnectionError('connection_unavailable')
    return dict(zip(CONNECTION_COLUMNS, row))


def _evidence(kind, status='never', *, revision=None, code=None, models=None):
    message = ('No Director test has run.' if kind == 'test' else 'Model discovery has not run.')
    if status == 'passed':
        message = ('A small Director request returned a valid storyboard. Other prompts and GPU fit remain unverified.'
                   if kind == 'test' else 'Model list read succeeded. This does not verify text generation.')
    elif status == 'failed':
        message = str(ModelConnectionError(code or 'provider_failed'))
    value = {'status': status, 'checked_at': int(time.time()) if status != 'never' else None,
             'revision': revision, 'code': code, 'message': message}
    if kind == 'discovery':
        value['models'] = models or []
    return value


def _safe(row):
    config = json.loads(row['config'])
    result = {key: config.get(key) for key in CONFIG_FIELDS}
    bridge = None
    if config['transport'] == 'bridge':
        now = time.time()
        bridge = {'online': bool(row['enabled'] and not row['deleted'] and row['bridge_token_hash']
                                 and row['bridge_token_expires'] > now and row['last_seen'] > now - BRIDGE_ONLINE_SECONDS),
                  'last_seen': int(row['last_seen']) or None, 'worker_id': row['worker_id'] or None,
                  'device': row['device'] or None, 'token_set': bool(row['bridge_token_hash']),
                  'token_expires': row['bridge_token_expires'] or None}
    result.update(id=row['id'], name=row['name'], revision=row['revision'],
                  enabled=bool(row['enabled'] and not row['deleted']), key_set=bool(row['secret']),
                  test=json.loads(row['test']), discovery=json.loads(row['discovery']), bridge=bridge)
    return result


def list_connections(db, actor, workspace, *, session_hash, root=None):
    with _scope(db, actor, workspace, 'read', session_hash)() as c:
        rows = c.execute('SELECT ' + ','.join(CONNECTION_COLUMNS) +
                         ' FROM model_connections WHERE workspace=? AND deleted=0 ORDER BY created,id', (workspace,)).fetchall()
        return [_safe(dict(zip(CONNECTION_COLUMNS, row))) for row in rows]


def _expect(row, revision):
    if _revision(revision) != row['revision']:
        raise ModelConnectionError('connection_changed')


def _fail_job(c, identifier, code, now=None):
    c.execute("""UPDATE model_bridge_jobs SET status='failed',error_code=?,request=?,result=?,
                 lease_until=0,updated=? WHERE id=? AND status IN ('queued','running')""",
              (code, b'', b'', time.time() if now is None else now, identifier))


def _invalidate(c, workspace, identifier):
    for (job,) in c.execute("SELECT id FROM model_bridge_jobs WHERE workspace=? AND connection_id=? AND status IN ('queued','running')",
                           (workspace, identifier)).fetchall():
        _fail_job(c, job, 'bridge_revoked')


def save_connection(db, actor, workspace, data, *, session_hash, root=None):
    import model_providers
    if not isinstance(data, dict):
        raise ModelConnectionError('invalid_input')
    for flag in ('enabled', 'clear_api_key'):
        if flag in data and type(data[flag]) is not bool:
            raise ModelConnectionError('invalid_input')
    supplied_key = data.get('api_key', '')
    if not isinstance(supplied_key, str) or len(supplied_key) > 8192 or any(ord(ch) < 32 or ord(ch) == 127 for ch in supplied_key):
        raise ModelConnectionError('invalid_input')
    if supplied_key and data.get('clear_api_key'):
        raise ModelConnectionError('invalid_input')
    with _scope(db, actor, workspace, 'connections.write', session_hash)() as c:
        previous = _connection(c, workspace, data['id']) if data.get('id') else None
        if previous:
            _expect(previous, data.get('expected_revision'))
        elif data.get('expected_revision', 0) != 0 or type(data.get('expected_revision', 0)) is not int:
            raise ModelConnectionError('invalid_revision')
        if not previous and c.execute('SELECT count(*) FROM model_connections WHERE workspace=? AND deleted=0',
                                      (workspace,)).fetchone()[0] >= MAX_CONNECTIONS:
            raise ModelConnectionError('invalid_input')
        config = json.loads(previous['config']) if previous else {}
        config.update({key: data[key] for key in CONFIG_FIELDS if key in data})
        if config.get('transport') == 'bridge':
            if data.get('base_url'):
                raise ModelConnectionError('invalid_input')
            config['base_url'] = ''
        config = model_providers.validate_config(config)
        config = {key: config.get(key) for key in CONFIG_FIELDS}
        name = _text(data.get('name', previous['name'] if previous else ''), 100)
        if config['transport'] == 'bridge' and supplied_key:
            raise ModelConnectionError('invalid_input')
        # Never silently replace a lost development key after records exist.
        cipher = _cipher(root, create=not c.execute('SELECT 1 FROM model_connections LIMIT 1').fetchone())
        identifier = previous['id'] if previous else uuid.uuid4().hex
        secret = previous['secret'] if previous else b''
        if supplied_key:
            secret = _seal(cipher, 'credential', workspace, identifier, {'api_key': supplied_key})
        elif data.get('clear_api_key') or config['transport'] == 'bridge':
            secret = b''
        elif secret:
            _credential(root, previous)  # Refuse to preserve unreadable swapped ciphertext.
        revision = previous['revision'] + 1 if previous else 1
        enabled = data.get('enabled', bool(previous['enabled']) if previous else True)
        now = time.time()
        test, discovery = _json(_evidence('test')), _json(_evidence('discovery'))
        if previous:
            c.execute('''UPDATE model_connections SET name=?,config=?,secret=?,revision=?,enabled=?,
                         test=?,discovery=?,bridge_token_hash='',bridge_token_expires=0,
                         last_seen=0,worker_id='',device='',updated=? WHERE id=? AND workspace=?''',
                      (name, _json(config), secret, revision, int(enabled), test, discovery, now, identifier, workspace))
            _invalidate(c, workspace, identifier)
        else:
            c.execute('INSERT INTO model_connections VALUES(' + ','.join('?' for _ in CONNECTION_COLUMNS) + ')',
                      (identifier, workspace, name, _json(config), secret, revision, int(enabled), 0,
                       test, discovery, '', 0, 0, '', '', now, now))
        return _safe(_connection(c, workspace, identifier))


def _route(c, workspace):
    row = c.execute('SELECT connection_id,revision FROM model_routes WHERE workspace=?', (workspace,)).fetchone()
    result = {'revision': row[1] if row else 0, 'connection_id': row[0] if row else None,
              'connection_revision': None, 'connection': None}
    if row and row[0]:
        selected = _connection(c, workspace, row[0], include_deleted=True)
        result.update(connection_revision=selected['revision'], connection=_safe(selected))
    return result


def route(db, actor, workspace, *, session_hash):
    with _scope(db, actor, workspace, 'read', session_hash)() as c:
        return _route(c, workspace)


def set_route(db, actor, workspace, data, *, session_hash):
    if not isinstance(data, dict) or 'connection_id' not in data:
        raise ModelConnectionError('invalid_input')
    with _scope(db, actor, workspace, 'connections.write', session_hash)() as c:
        current = _route(c, workspace)
        if _revision(data.get('expected_revision'), allow_zero=True) != current['revision']:
            raise ModelConnectionError('route_changed')
        identifier = data['connection_id']
        if identifier is not None:
            selected = _connection(c, workspace, identifier)
            _expect(selected, data.get('connection_revision'))
            if not selected['enabled']:
                raise ModelConnectionError('connection_unavailable')
        c.execute('''INSERT INTO model_routes VALUES(?,?,?,?) ON CONFLICT(workspace) DO UPDATE SET
                     connection_id=excluded.connection_id,revision=excluded.revision,updated=excluded.updated''',
                  (workspace, identifier, current['revision'] + 1, time.time()))
        # Route-bound work cannot complete against a different routing decision.
        for (job,) in c.execute("SELECT id FROM model_bridge_jobs WHERE workspace=? AND route_revision IS NOT NULL AND status IN ('queued','running')",
                               (workspace,)).fetchall():
            _fail_job(c, job, 'bridge_revoked')
        return _route(c, workspace)


def _credential(root, row):
    if not row['secret']:
        return ''
    value = _open(root, row['secret'], 'credential', row['workspace'], row['id'])
    if not isinstance(value, dict) or not isinstance(value.get('api_key'), str) or not value['api_key']:
        raise ModelConnectionError('secret_unreadable')
    return value['api_key']


def _check_snapshot(c, workspace, identifier, revision, route_revision=None):
    row = _connection(c, workspace, identifier)
    if not row['enabled']:
        raise ModelConnectionError('connection_unavailable')
    _expect(row, revision)
    if route_revision is not None:
        current = _route(c, workspace)
        if current['revision'] != route_revision or current['connection_id'] != identifier:
            raise ModelConnectionError('route_changed')
    return row


def _messages(value):
    if not isinstance(value, list) or not 1 <= len(value) <= MAX_MESSAGES:
        raise ModelConnectionError('invalid_input')
    result = []
    for message in value:
        if (not isinstance(message, dict) or set(message) != {'role', 'content'}
                or message['role'] not in ('system', 'user', 'assistant')
                or not isinstance(message['content'], str) or not message['content'].strip()
                or '\x00' in message['content']):
            raise ModelConnectionError('invalid_input')
        result.append({'role': message['role'], 'content': message['content']})
    try:
        if len(_json(result).encode()) > MAX_MESSAGE_BYTES:
            raise ModelConnectionError('invalid_input')
    except UnicodeError:
        raise ModelConnectionError('invalid_input') from None
    return result


def _answer(value, secret=''):
    try:
        if not isinstance(value, str) or not value.strip() or '\x00' in value or len(value.encode()) > MAX_OUTPUT_BYTES:
            raise ModelConnectionError('invalid_response')
    except UnicodeError:
        raise ModelConnectionError('invalid_response') from None
    if secret and secret in value:
        raise ModelConnectionError('secret_echo')
    return value


def _provider_error(error):
    # Provider exceptions, response bodies and URLs never become service errors.
    import model_providers
    if isinstance(error, ModelConnectionError):
        return error
    if isinstance(error, model_providers.ModelProviderError):
        return ModelConnectionError(error.code)
    return ModelConnectionError('provider_failed')


@contextlib.contextmanager
def _inference_slot():
    """Bound network/wait occupancy per API process, without a database lock."""
    if not _INFERENCE_SLOTS.acquire(blocking=False):
        raise ModelConnectionError('model_busy')
    try:
        yield
    finally:
        _INFERENCE_SLOTS.release()


def _bound(db, actor, workspace, session_hash, root, row, route_revision, permission):
    identifier, revision = row['id'], row['revision']
    config = json.loads(row['config'])
    metadata = {'connection_id': identifier, 'connection_revision': revision,
                'route_revision': route_revision, 'adapter': config['adapter'],
                'model': config['model'], 'transport': config['transport']}

    def check_current(connection=None):
        if connection is None:
            with _scope(db, actor, workspace, permission, session_hash)() as c:
                _check_snapshot(c, workspace, identifier, revision, route_revision)
        else:
            # Caller owns an already-open mutation transaction. Revalidate in
            # that same lock before it persists a generated batch or campaign.
            _authority(connection, actor, workspace, session_hash, permission)
            _check_snapshot(connection, workspace, identifier, revision, route_revision)
        return dict(metadata)

    def generate(messages, max_output_tokens=None):
        messages = _messages(messages)
        limit = config['max_output_tokens'] if max_output_tokens is None else min(
            config['max_output_tokens'], _integer(max_output_tokens, 1, 8192))
        with _scope(db, actor, workspace, permission, session_hash)() as c:
            current = _check_snapshot(c, workspace, identifier, revision, route_revision)
            key = _credential(root, current)
        try:
            with _inference_slot():
                if config['transport'] == 'bridge':
                    text = _bridge_generate(db, actor, workspace, session_hash, root, current,
                                            route_revision, permission, messages, limit)
                else:
                    import model_providers
                    started = time.monotonic()
                    text = model_providers.generate(dict(config), key, messages, max_output_tokens=limit)
                    if time.monotonic() - started > config['timeout_seconds']:
                        raise ModelConnectionError('request_timeout')
                    text = _answer(text, key)
            check_current()
            return text
        except PermissionError:
            raise
        except Exception as error:
            # Recheck even when a remote request failed; never reuse stale access.
            check_current()
            raise _provider_error(error) from None
        finally:
            key = ''
            messages = None

    return generate, dict(metadata), check_current


def bind(db, actor, workspace, request, *, session_hash, root=None):
    if not isinstance(request, dict):
        raise ModelConnectionError('invalid_input')
    with _scope(db, actor, workspace, 'content.write', session_hash)() as c:
        current = _route(c, workspace)
        if not current['connection_id']:
            raise ModelConnectionError('route_unset')
        if _revision(request.get('model_route_revision')) != current['revision']:
            raise ModelConnectionError('route_changed')
        row = _check_snapshot(c, workspace, current['connection_id'],
                              request.get('model_connection_revision'), current['revision'])
    return _bound(db, actor, workspace, session_hash, root, row, current['revision'], 'content.write')


def _record_evidence(db, actor, workspace, session_hash, identifier, revision, kind, evidence):
    with _scope(db, actor, workspace, 'connections.write', session_hash)() as c:
        row = _check_snapshot(c, workspace, identifier, revision)
        c.execute('UPDATE model_connections SET ' + kind + '=?,updated=? WHERE workspace=? AND id=?',
                  (_json(evidence), time.time(), workspace, identifier))
        return {'connection': _safe(_connection(c, workspace, identifier))}


def action(db, actor, workspace, data, *, session_hash, root=None):
    if not isinstance(data, dict) or data.get('action') not in ('discover', 'test', 'disable', 'delete', 'bridge_token', 'revoke_bridge'):
        raise ModelConnectionError('invalid_input')
    operation = data['action']
    with _scope(db, actor, workspace, 'connections.write', session_hash)() as c:
        row = _connection(c, workspace, data.get('id'))
        _expect(row, data.get('expected_revision'))
        config = json.loads(row['config'])
        if operation in ('disable', 'delete', 'bridge_token', 'revoke_bridge'):
            if operation in ('bridge_token', 'revoke_bridge') and config['transport'] != 'bridge':
                raise ModelConnectionError('bridge_only')
            if operation == 'bridge_token' and not row['enabled']:
                raise ModelConnectionError('connection_unavailable')
            expires = int(time.time()) + _integer(data.get('expires_hours', 24), 1, 168) * 3600 if operation == 'bridge_token' else 0
            token = 'mbr_' + secrets.token_urlsafe(32) if operation == 'bridge_token' else ''
            digest = hashlib.sha256(token.encode()).hexdigest() if token else ''
            c.execute('''UPDATE model_connections SET revision=revision+1,enabled=?,deleted=?,
                         secret=?,bridge_token_hash=?,bridge_token_expires=?,last_seen=0,worker_id='',device='',
                         test=?,discovery=?,updated=? WHERE workspace=? AND id=?''',
                      (0 if operation in ('disable', 'delete') else row['enabled'], int(operation == 'delete'),
                       b'' if operation == 'delete' else row['secret'], digest, expires,
                       _json(_evidence('test')), _json(_evidence('discovery')), time.time(), workspace, row['id']))
            _invalidate(c, workspace, row['id'])
            if operation == 'delete':
                return {'deleted': True, 'id': row['id']}
            result = {'connection': _safe(_connection(c, workspace, row['id']))}
            if token:
                result.update(worker_token=token, expires_at=expires)
            return result
        if not row['enabled']:
            raise ModelConnectionError('connection_unavailable')
        if operation == 'discover' and config['transport'] == 'bridge':
            raise ModelConnectionError('direct_only')
    generator, _, check = _bound(db, actor, workspace, session_hash, root, row, None, 'connections.write')
    key = ''
    try:
        models = None
        if operation == 'test':
            import director
            director.plan({'topic': 'A useful creative habit', 'language': 'en', 'duration': 17,
                           'provider': 'connection'}, generate=generator)
        else:
            import model_providers
            with _scope(db, actor, workspace, 'connections.write', session_hash)() as c:
                current = _check_snapshot(c, workspace, row['id'], row['revision'])
                key = _credential(root, current)
            with _inference_slot():
                found = model_providers.discover(dict(config), key)
            if not isinstance(found, list) or len(found) > MAX_MODELS:
                raise ModelConnectionError('invalid_response')
            models = []
            seen = set()
            for value in found:
                if not isinstance(value, dict):
                    raise ModelConnectionError('invalid_response')
                model = _text(value.get('id'), 256)
                if key and key in model:
                    raise ModelConnectionError('secret_echo')
                if model not in seen:
                    seen.add(model)
                    models.append({'id': model})
        check()
        evidence = _evidence(operation if operation == 'test' else 'discovery', 'passed', revision=row['revision'], models=models)
    except PermissionError:
        raise
    except Exception as error:
        check()  # A stale test never overwrites evidence on a new revision.
        evidence = _evidence(operation if operation == 'test' else 'discovery', 'failed',
                             revision=row['revision'], code=_provider_error(error).code)
    finally:
        key = ''
    return _record_evidence(db, actor, workspace, session_hash, row['id'], row['revision'],
                            'test' if operation == 'test' else 'discovery', evidence)


def _authority(c, actor, workspace, session_hash, permission):
    workspaces._session(c, actor, session_hash)
    selected = c.execute('SELECT workspace FROM workspace_sessions WHERE token=?', (session_hash,)).fetchone()
    if selected != (workspace,):
        raise PermissionError('The active workspace changed; refresh and try again')
    workspaces.require_in_transaction(c, actor, workspace, permission)


def _request_authority(c, job):
    _authority(c, job['actor'], job['workspace'], job['session_hash'], job['permission'])
    return _check_snapshot(c, job['workspace'], job['connection_id'], job['connection_revision'], job['route_revision'])


def _expire(c, now):
    rows = c.execute('''SELECT j.id,j.deadline,j.lease_until,j.status,c.enabled,c.deleted,
                        c.revision,c.bridge_token_expires,j.connection_revision
                        FROM model_bridge_jobs j JOIN model_connections c ON c.id=j.connection_id
                        WHERE j.status IN ('queued','running')''').fetchall()
    for identifier, deadline, lease, status, enabled, deleted, revision, expiry, expected in rows:
        if not enabled or deleted or revision != expected or expiry <= now:
            _fail_job(c, identifier, 'bridge_revoked', now)
        elif deadline <= now or (status == 'running' and lease <= now):
            _fail_job(c, identifier, 'bridge_timeout' if deadline <= now else 'bridge_lease_lost', now)
    c.execute("DELETE FROM model_bridge_jobs WHERE status IN ('completed','failed') AND updated<?",
              (now - COMPLETED_RETENTION_SECONDS,))


def _job(c, identifier):
    _identifier(identifier)
    row = c.execute('SELECT ' + ','.join(JOB_COLUMNS) + ' FROM model_bridge_jobs WHERE id=?', (identifier,)).fetchone()
    if not row:
        raise ModelConnectionError('bridge_job_unavailable')
    return dict(zip(JOB_COLUMNS, row))


def _bridge_generate(db, actor, workspace, session_hash, root, row, route_revision, permission, messages, limit):
    config = json.loads(row['config'])
    identifier = uuid.uuid4().hex
    started = time.monotonic()
    deadline = time.time() + config['timeout_seconds']
    with _scope(db, actor, workspace, permission, session_hash)() as c:
        current = _check_snapshot(c, workspace, row['id'], row['revision'], route_revision)
        now = time.time()
        _expire(c, now)
        if not _safe(current)['bridge']['online']:
            raise ModelConnectionError('bridge_offline')
        if c.execute("SELECT count(*) FROM model_bridge_jobs WHERE workspace=? AND status IN ('queued','running')",
                     (workspace,)).fetchone()[0] >= MAX_ACTIVE_BRIDGE_JOBS:
            raise ModelConnectionError('bridge_busy')
        payload = {'messages': messages, 'model': config['model'], 'max_output_tokens': limit,
                   'json_mode': config['json_mode'], 'token_parameter': config['token_parameter']}
        encrypted = _seal(_cipher(root), 'bridge_request', workspace, row['id'], payload, identifier)
        c.execute('INSERT INTO model_bridge_jobs VALUES(' + ','.join('?' for _ in JOB_COLUMNS) + ')',
                  (identifier, workspace, row['id'], row['revision'], route_revision, actor, session_hash,
                   permission, encrypted, b'', 'queued', deadline, '', 0, '', '', '', now, now))
    failure_code = 'bridge_revoked'
    try:
        while True:
            failed, text = None, None
            with _scope(db, actor, workspace, permission, session_hash)() as c:
                _expire(c, time.time())
                current = _check_snapshot(c, workspace, row['id'], row['revision'], route_revision)
                job = _job(c, identifier)
                if job['status'] == 'completed':
                    value = _open(root, job['result'], 'bridge_result', workspace, row['id'], identifier)
                    if not isinstance(value, dict) or value.get('model') != config['model']:
                        raise ModelConnectionError('invalid_response')
                    text = _answer(value.get('text'))
                    c.execute('UPDATE model_bridge_jobs SET request=?,result=?,updated=? WHERE id=?',
                              (b'', b'', time.time(), identifier))
                elif job['status'] == 'failed':
                    failed = job['error_code'] or 'bridge_failed'
                elif time.monotonic() - started >= config['timeout_seconds']:
                    _fail_job(c, identifier, 'bridge_timeout')
                    failed = 'bridge_timeout'
            if failed:
                failure_code = failed
                raise ModelConnectionError(failed)
            if text is not None:
                return text
            threading.Event().wait(.15)
    finally:
        # Even a removed member's aborted wait can clear its own bounded job.
        # This uses only the server-generated identity, never a client job ID.
        with db() as c:
            c.execute('BEGIN IMMEDIATE')
            _expire(c, time.time())
            _fail_job(c, identifier, failure_code)
            c.execute('UPDATE model_bridge_jobs SET request=?,result=? WHERE id=?', (b'', b'', identifier))
        messages = None


def _worker_metadata(data):
    if not isinstance(data, dict):
        raise ModelConnectionError('invalid_input')
    worker = data.get('worker_id')
    if not isinstance(worker, str) or not re.fullmatch(r'[A-Za-z0-9._:-]{1,80}', worker):
        raise ModelConnectionError('invalid_input')
    return worker, _text(data.get('model'), 256), _text(data.get('adapter'), 32), _text(data.get('device'), 120)


def _authenticate(c, token):
    if not isinstance(token, str) or not re.fullmatch(r'mbr_[A-Za-z0-9_-]{43}', token):
        raise ModelConnectionError('bridge_unauthorized', status=403)
    digest = hashlib.sha256(token.encode()).hexdigest()
    row = c.execute('SELECT ' + ','.join(CONNECTION_COLUMNS) +
                    ' FROM model_connections WHERE bridge_token_hash=?', (digest,)).fetchone()
    if not row:
        raise ModelConnectionError('bridge_unauthorized', status=403)
    value = dict(zip(CONNECTION_COLUMNS, row))
    if (not hmac.compare_digest(value['bridge_token_hash'], digest) or not value['enabled'] or value['deleted']
            or value['bridge_token_expires'] <= time.time()
            or json.loads(value['config'])['transport'] != 'bridge'):
        raise ModelConnectionError('bridge_unauthorized', status=403)
    return value


def _touch_worker(c, row, data, now):
    worker, model, adapter, device = _worker_metadata(data)
    config = json.loads(row['config'])
    if model != config['model'] or adapter != config['adapter']:
        raise ModelConnectionError('bridge_worker_mismatch')
    if row['worker_id'] and row['worker_id'] != worker and row['last_seen'] > now - BRIDGE_ONLINE_SECONDS:
        raise ModelConnectionError('bridge_worker_conflict')
    c.execute('UPDATE model_connections SET worker_id=?,device=?,last_seen=? WHERE id=?',
              (worker, device, now, row['id']))
    return worker


def _lease_job(c, row, worker, identifier, lease, now):
    job = _job(c, identifier)
    if (job['connection_id'] != row['id'] or job['workspace'] != row['workspace']
            or job['connection_revision'] != row['revision'] or job['worker_id'] != worker
            or not isinstance(lease, str) or not re.fullmatch(r'[0-9a-f]{48}', lease)
            or not hmac.compare_digest(job['lease_token'], lease)):
        raise ModelConnectionError('bridge_job_unavailable')
    if (job['status'] not in ('running', 'completed', 'failed') or job['deadline'] <= now
            or (job['status'] == 'failed' and not job['completion_hash'])):
        raise ModelConnectionError('bridge_lease_lost')
    if job['status'] == 'running' and job['lease_until'] <= now:
        raise ModelConnectionError('bridge_lease_lost')
    try:
        _request_authority(c, job)
    except (PermissionError, ModelConnectionError):
        _fail_job(c, job['id'], 'bridge_revoked', now)
        raise ModelConnectionError('bridge_revoked') from None
    return job


def bridge_poll(db, token, data, *, root=None):
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        now = time.time()
        row = _authenticate(c, token)
        _expire(c, now)
        worker = _touch_worker(c, row, data, now)
        candidates = c.execute('SELECT ' + ','.join(JOB_COLUMNS) +
                               " FROM model_bridge_jobs WHERE connection_id=? AND status IN ('queued','running') ORDER BY created,id",
                               (row['id'],)).fetchall()
        for raw in candidates:
            job = dict(zip(JOB_COLUMNS, raw))
            if job['status'] == 'running' and job['worker_id'] != worker:
                return {'job': None, 'poll_after_seconds': POLL_SECONDS}
            try:
                _request_authority(c, job)
            except (PermissionError, ModelConnectionError):
                _fail_job(c, job['id'], 'bridge_revoked', now)
                continue
            try:
                payload = _open(root, job['request'], 'bridge_request', row['workspace'], row['id'], job['id'])
                if not isinstance(payload, dict):
                    raise ModelConnectionError('invalid_response')
                _messages(payload.get('messages'))
            except ModelConnectionError:
                _fail_job(c, job['id'], 'invalid_response', now)
                continue
            lease = job['lease_token'] if job['status'] == 'running' else secrets.token_hex(24)
            until = min(now + BRIDGE_LEASE_SECONDS, job['deadline'])
            c.execute("UPDATE model_bridge_jobs SET status='running',worker_id=?,lease_token=?,lease_until=?,updated=? WHERE id=?",
                      (worker, lease, until, now, job['id']))
            return {'job': {'id': job['id'], 'lease_token': lease, 'deadline': job['deadline'],
                            'lease_seconds': BRIDGE_LEASE_SECONDS, **payload}, 'poll_after_seconds': POLL_SECONDS}
        return {'job': None, 'poll_after_seconds': POLL_SECONDS}


def bridge_heartbeat(db, token, data, *, root=None):
    failure = None
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        now = time.time()
        row = _authenticate(c, token)
        _expire(c, now)
        worker = _touch_worker(c, row, data, now)
        result = {'ok': True, 'lease_seconds': BRIDGE_LEASE_SECONDS}
        try:
            if data.get('job_id') is not None or data.get('lease_token') is not None:
                job = _lease_job(c, row, worker, data.get('job_id'), data.get('lease_token'), now)
                if job['status'] != 'running':
                    raise ModelConnectionError('bridge_lease_lost')
                c.execute('UPDATE model_bridge_jobs SET lease_until=?,updated=? WHERE id=?',
                          (min(now + BRIDGE_LEASE_SECONDS, job['deadline']), now, job['id']))
                result['deadline'] = job['deadline']
        except ModelConnectionError as error:
            failure = error
    if failure:
        raise failure
    return result


def bridge_complete(db, token, data, *, root=None):
    if not isinstance(data, dict):
        raise ModelConnectionError('invalid_input')
    worker = data.get('worker_id')
    if not isinstance(worker, str) or not re.fullmatch(r'[A-Za-z0-9._:-]{1,80}', worker):
        raise ModelConnectionError('invalid_input')
    if ('result' in data) == ('error' in data):
        raise ModelConnectionError('invalid_input')
    error = data.get('error')
    if 'error' in data and (not isinstance(error, str) or error not in WORKER_ERRORS):
        raise ModelConnectionError('invalid_input')
    value = data.get('result')
    if 'result' in data:
        if not isinstance(value, dict) or set(value) != {'text', 'model'}:
            raise ModelConnectionError('invalid_response')
        value = {'text': _answer(value['text'], token), 'model': _text(value['model'], 256)}
    digest = hashlib.sha256(_json({'result': value, 'error': error}).encode()).hexdigest()
    failure = None
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        now = time.time()
        row = _authenticate(c, token)
        _expire(c, now)
        try:
            job = _lease_job(c, row, worker, data.get('job_id'), data.get('lease_token'), now)
            if job['status'] in ('completed', 'failed'):
                if not hmac.compare_digest(job['completion_hash'], digest):
                    raise ModelConnectionError('bridge_job_unavailable')
            else:
                if value is not None and value['model'] != json.loads(row['config'])['model']:
                    raise ModelConnectionError('bridge_worker_mismatch')
                encrypted = _seal(_cipher(root), 'bridge_result', row['workspace'], row['id'], value, job['id']) if value is not None else b''
                c.execute('''UPDATE model_bridge_jobs SET status=?,request=?,result=?,completion_hash=?,
                             error_code=?,updated=? WHERE id=?''',
                          ('completed' if value is not None else 'failed', b'', encrypted, digest, error or '', now, job['id']))
                c.execute('UPDATE model_connections SET last_seen=? WHERE id=?', (now, row['id']))
        except ModelConnectionError as error:
            failure = error
    if failure:
        raise failure
    return {'ok': True}
