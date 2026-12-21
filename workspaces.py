"""Account-owned personal workspaces and explicitly shared team workspaces.

Membership is checked from the database on every request. Session selection never
silently changes after a removal. Owner identity and billing ownership are fixed;
all team renders use that owner's existing credit pool and active-job allowance.
This module creates invitation links for manual sharing and sends no messages.
"""
from __future__ import annotations

import hashlib
import os
import re
import secrets
import time
import uuid
from urllib.parse import urlsplit

import billing

PERMISSIONS = {
    'viewer': frozenset({'read'}),
    'editor': frozenset({'read', 'content.write'}),
    'admin': frozenset({'read', 'content.write', 'publish.write', 'connections.write', 'members.manage'}),
    'owner': frozenset({'read', 'content.write', 'publish.write', 'connections.write', 'members.manage', 'billing.manage'}),
}
INVITE_ROLES = ('admin', 'editor', 'viewer')


def _now():
    return int(time.time())


def _id(value):
    if not isinstance(value, str) or not re.fullmatch(r'[0-9a-f]{32}', value):
        raise ValueError('Invalid workspace or account identifier')
    return value


def _limit(name, default, maximum):
    value = int(os.getenv(name, str(default)))
    if not 1 <= value <= maximum:
        raise ValueError(name + ' is outside the supported range')
    return value


def _email(value):
    if not isinstance(value, str) or any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        raise ValueError('A valid email address is required')
    value = value.strip().lower()
    if len(value) > 254 or not re.fullmatch(r'[^@\s\x00-\x1f\x7f]+@[^@\s\x00-\x1f\x7f]+\.[^@\s\x00-\x1f\x7f]+', value):
        raise ValueError('A valid email address is required')
    return value


def _name(value):
    if not isinstance(value, str) or not 1 <= len(value.strip()) <= 100 or any(ord(ch) < 32 or ord(ch) == 127 for ch in value):
        raise ValueError('Workspace name must contain 1–100 characters')
    return value.strip()


def _token_hash(value):
    if not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9_-]{43}', value):
        raise ValueError('Invitation is invalid or expired')
    return hashlib.sha256(value.encode()).hexdigest()


def init(db):
    # Each initializer takes the same transaction lock, including concurrent
    # first startup against PostgreSQL system catalogs.
    billing.init(db)
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        c.executescript('''
            CREATE TABLE IF NOT EXISTS studio_workspaces(
                id TEXT PRIMARY KEY, name TEXT NOT NULL, owner_uid TEXT NOT NULL REFERENCES users(id),
                kind TEXT NOT NULL, created BIGINT NOT NULL,
                CHECK(kind IN ('personal','team')),
                CHECK(kind != 'personal' OR id=owner_uid));
            CREATE TABLE IF NOT EXISTS workspace_members(
                workspace TEXT NOT NULL REFERENCES studio_workspaces(id) ON DELETE CASCADE,
                uid TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                role TEXT NOT NULL, created BIGINT NOT NULL,
                PRIMARY KEY(workspace,uid), CHECK(role IN ('owner','admin','editor','viewer')));
            CREATE INDEX IF NOT EXISTS workspace_members_user_idx ON workspace_members(uid);
            CREATE TABLE IF NOT EXISTS workspace_sessions(
                token TEXT PRIMARY KEY REFERENCES sessions(token) ON DELETE CASCADE,
                workspace TEXT NOT NULL REFERENCES studio_workspaces(id) ON DELETE CASCADE,
                changed BIGINT NOT NULL);
            CREATE TABLE IF NOT EXISTS workspace_invites(
                id TEXT PRIMARY KEY, workspace TEXT NOT NULL REFERENCES studio_workspaces(id) ON DELETE CASCADE,
                email TEXT NOT NULL, role TEXT NOT NULL, token_hash TEXT UNIQUE NOT NULL,
                expires BIGINT NOT NULL, created BIGINT NOT NULL,
                created_by TEXT NOT NULL REFERENCES users(id), status TEXT NOT NULL,
                accepted_by TEXT REFERENCES users(id), accepted_at BIGINT NOT NULL,
                CHECK(role IN ('admin','editor','viewer')),
                CHECK(status IN ('pending','accepted','revoked')));
            CREATE INDEX IF NOT EXISTS workspace_invites_owner_idx ON workspace_invites(workspace,email,status)
        ''')


def _public(row):
    if not row:
        raise PermissionError('Workspace access denied')
    wid, name, owner, kind, created, role = row
    if role not in PERMISSIONS:
        raise PermissionError('Workspace access denied')
    return dict(id=wid, name=name, owner_uid=owner, kind=kind, created=created,
                role=role, permissions=sorted(PERMISSIONS[role]), billing_uid=owner)


def _member(c, actor_uid, workspace_id, permission='read'):
    _id(actor_uid); _id(workspace_id)
    row = c.execute('''SELECT w.id,w.name,w.owner_uid,w.kind,w.created,m.role
        FROM studio_workspaces w JOIN workspace_members m ON m.workspace=w.id
        WHERE w.id=? AND m.uid=?''', (workspace_id, actor_uid)).fetchone()
    result = _public(row)
    if result['role'] == 'owner' and result['owner_uid'] != actor_uid:
        raise PermissionError('Workspace access denied')
    if permission not in result['permissions']:
        raise PermissionError('Your workspace role does not permit this action')
    return result


def require(db, actor_uid, workspace_id, permission='read'):
    """Reusable authorization for handlers or background action dispatch."""
    with db() as c:
        return _member(c, actor_uid, workspace_id, permission)



def require_in_transaction(c, actor_uid, workspace_id, permission='read'):
    """Validate scope inside an existing transaction, without another connection."""
    return _member(c, actor_uid, workspace_id, permission)


class _ScopedConnection:
    """A single connection whose writes share a lock with membership changes.

    Authorization is delayed until entering the context or executing the first
    statement. This also supports legacy ``closing(db())`` callers. An explicit
    commit/rollback requires a new check before later use of the connection.
    """
    def __init__(self, connection, actor_uid, workspace_id, permission, session_hash=None):
        self._connection = connection
        self._actor_uid = actor_uid
        self._workspace_id = workspace_id
        self._permission = permission
        self._session_hash = session_hash
        self._active = False
        self._closed = False
        self._begin_cursor = None

    def _authorize(self):
        if self._closed:
            raise RuntimeError('Workspace connection is closed')
        if not self._active:
            try:
                self._begin_cursor = self._connection.execute('BEGIN IMMEDIATE')
                if self._session_hash is not None:
                    _session(self._connection, self._actor_uid, self._session_hash)
                    selected = self._connection.execute('SELECT workspace FROM workspace_sessions WHERE token=?',
                                                        (self._session_hash,)).fetchone()
                    if not selected or selected[0] != self._workspace_id:
                        raise PermissionError('The active workspace changed; refresh and try again')
                _member(self._connection, self._actor_uid, self._workspace_id, self._permission)
                self._active = True
            except BaseException:
                try:
                    self._connection.rollback()
                finally:
                    self.close()
                raise

    def __enter__(self):
        self._authorize()
        return self

    def __exit__(self, kind, value, tb):
        if self._closed:
            return False
        try:
            return self._connection.__exit__(kind, value, tb)
        finally:
            self._closed = True
            self._active = False

    def execute(self, sql, parameters=()):
        self._authorize()
        if sql.strip().rstrip(';').strip().upper() == 'BEGIN IMMEDIATE':
            return self._begin_cursor
        return self._connection.execute(sql, parameters)

    def executemany(self, sql, parameters):
        self._authorize()
        return self._connection.executemany(sql, parameters)

    def executescript(self, sql):
        for statement in sql.split(';'):
            if statement.strip():
                self.execute(statement)

    def commit(self):
        self._connection.commit()
        self._active = False

    def rollback(self):
        self._connection.rollback()
        self._active = False

    def close(self):
        self._connection.close()
        self._closed = True
        self._active = False

    def __getattr__(self, name):
        return getattr(self._connection, name)


def scoped_db(db, actor_uid, workspace_id, permission, session_hash=None):
    """Return a legacy-compatible DB factory with atomic scope authorization.

    Use this factory for mutations, not for background render workers. Every
    independent connection acquires the existing control-plane lock and checks
    the actor's current role before the first operation in that transaction.
    """
    _id(actor_uid); _id(workspace_id)
    if permission not in PERMISSIONS['owner']:
        raise ValueError('Unknown workspace permission')
    return lambda: _ScopedConnection(db(), actor_uid, workspace_id, permission, session_hash)


def ensure_personal_in_transaction(c, uid):
    _id(uid)
    if not c.execute('SELECT 1 FROM users WHERE id=?', (uid,)).fetchone():
        raise PermissionError('Account unavailable')
    now = _now()
    c.execute('''INSERT INTO studio_workspaces VALUES(?,?,?,?,?) ON CONFLICT(id) DO NOTHING''',
              (uid, 'Personal workspace', uid, 'personal', now))
    existing = c.execute('SELECT owner_uid,kind FROM studio_workspaces WHERE id=?', (uid,)).fetchone()
    if existing != (uid, 'personal'):
        raise PermissionError('Personal workspace ownership is inconsistent')
    c.execute('''INSERT INTO workspace_members VALUES(?,?,?,?) ON CONFLICT(workspace,uid) DO NOTHING''',
              (uid, uid, 'owner', now))
    billing.bind_workspace(c, uid, uid)
    result = _member(c, uid, uid)
    if result['role'] != 'owner':
        raise PermissionError('Personal workspace ownership is inconsistent')
    return result


def ensure_personal(db, uid):
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        return ensure_personal_in_transaction(c, uid)


def _session(c, actor_uid, session_hash):
    if not isinstance(session_hash, str) or not re.fullmatch(r'[0-9a-f]{64}', session_hash):
        raise PermissionError('An active account session is required')
    if not c.execute('SELECT 1 FROM sessions WHERE token=? AND uid=? AND expires>?',
                     (session_hash, actor_uid, _now())).fetchone():
        raise PermissionError('An active account session is required')


def resolve(db, actor_uid, session_hash):
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        _session(c, actor_uid, session_hash)
        personal = ensure_personal_in_transaction(c, actor_uid)
        selected = c.execute('SELECT workspace FROM workspace_sessions WHERE token=?', (session_hash,)).fetchone()
        if not selected:
            c.execute('INSERT INTO workspace_sessions VALUES(?,?,?)', (session_hash, personal['id'], _now()))
            return personal
        # Revocation fails this request rather than redirecting a mutation to an
        # unrelated personal workspace. The user can explicitly switch scopes.
        return _member(c, actor_uid, selected[0])


def listing(db, actor_uid):
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        ensure_personal_in_transaction(c, actor_uid)
        rows = c.execute('''SELECT w.id,w.name,w.owner_uid,w.kind,w.created,m.role
            FROM studio_workspaces w JOIN workspace_members m ON m.workspace=w.id
            WHERE m.uid=? ORDER BY w.kind,w.created,w.id''', (actor_uid,)).fetchall()
        return [_public(row) for row in rows]


def create(db, actor_uid, name):
    _id(actor_uid); name = _name(name)
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        ensure_personal_in_transaction(c, actor_uid)
        count = c.execute("SELECT count(*) FROM studio_workspaces WHERE owner_uid=? AND kind='team'", (actor_uid,)).fetchone()[0]
        if count >= _limit('MAX_OWNED_WORKSPACES', 10, 100):
            raise ValueError('Owned team workspace limit reached')
        wid = uuid.uuid4().hex
        now = _now()
        c.execute('INSERT INTO studio_workspaces VALUES(?,?,?,?,?)', (wid, name, actor_uid, 'team', now))
        c.execute('INSERT INTO workspace_members VALUES(?,?,?,?)', (wid, actor_uid, 'owner', now))
        billing.bind_workspace(c, wid, actor_uid)
        return _member(c, actor_uid, wid)


def switch(db, actor_uid, session_hash, workspace_id):
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        _session(c, actor_uid, session_hash)
        ensure_personal_in_transaction(c, actor_uid)
        result = _member(c, actor_uid, workspace_id)
        c.execute('''INSERT INTO workspace_sessions VALUES(?,?,?) ON CONFLICT(token) DO UPDATE SET
            workspace=excluded.workspace,changed=excluded.changed''', (session_hash, workspace_id, _now()))
        return result


def members(db, actor_uid, workspace_id):
    with db() as c:
        _member(c, actor_uid, workspace_id, 'members.manage')
        rows = c.execute('''SELECT m.uid,u.email,m.role,m.created FROM workspace_members m
            JOIN users u ON u.id=m.uid WHERE m.workspace=? ORDER BY m.created,m.uid''', (workspace_id,)).fetchall()
        return [dict(id=r[0], uid=r[0], email=r[1], role=r[2], created=r[3]) for r in rows]


def _shared(workspace):
    if workspace['kind'] != 'team':
        raise PermissionError('Create a team workspace before inviting members')


def _grantable(actor_role, requested_role):
    if requested_role not in INVITE_ROLES:
        raise ValueError('Choose admin, editor or viewer')
    if actor_role != 'owner' and requested_role == 'admin':
        raise PermissionError('Only the workspace owner can grant administrator access')


def _invite_url(token):
    origin = os.getenv('PUBLIC_ORIGIN', 'http://127.0.0.1:8000')
    parts = urlsplit(origin)
    if parts.scheme not in ('http', 'https') or not parts.netloc or parts.username or parts.password or parts.path not in ('', '/') or parts.query or parts.fragment:
        raise ValueError('PUBLIC_ORIGIN must be an exact HTTP or HTTPS origin')
    return origin.rstrip('/') + '/invite.html?token=' + token


def invite(db, actor_uid, workspace_id, email, role):
    email = _email(email)
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        workspace = _member(c, actor_uid, workspace_id, 'members.manage')
        _shared(workspace); _grantable(workspace['role'], role)
        if c.execute('''SELECT 1 FROM workspace_members m JOIN users u ON u.id=m.uid
            WHERE m.workspace=? AND u.email=?''', (workspace_id, email)).fetchone():
            raise ValueError('This account is already a workspace member')
        now = _now()
        if workspace['role'] != 'owner' and c.execute(
                "SELECT 1 FROM workspace_invites WHERE workspace=? AND email=? AND role='admin' AND status='pending' AND expires>?",
                (workspace_id, email, now)).fetchone():
            raise PermissionError('Only the workspace owner can manage administrator invitations')
        # Re-sending intentionally invalidates the previous unconsumed link.
        c.execute("UPDATE workspace_invites SET status='revoked' WHERE workspace=? AND email=? AND status='pending'",
                  (workspace_id, email))
        current = c.execute('SELECT count(*) FROM workspace_members WHERE workspace=?', (workspace_id,)).fetchone()[0]
        pending = c.execute("SELECT count(*) FROM workspace_invites WHERE workspace=? AND status='pending' AND expires>?", (workspace_id, now)).fetchone()[0]
        if current + pending >= _limit('MAX_WORKSPACE_MEMBERS', 50, 500):
            raise ValueError('Workspace member and pending invitation limit reached')
        token = secrets.token_urlsafe(32)
        url = _invite_url(token)
        invitation = uuid.uuid4().hex
        expires = now + 7*86400
        c.execute('INSERT INTO workspace_invites VALUES(?,?,?,?,?,?,?,?,?,?,?)',
                  (invitation, workspace_id, email, role, _token_hash(token), expires, now, actor_uid, 'pending', None, 0))
        return dict(id=invitation, workspace_id=workspace_id, email=email, role=role,
                    token=token, url=url, expires=expires, delivery='manual',
                    note='Share this link with the invited email owner. No message has been sent.')


def accept(db, actor_uid, token, email_verified):
    _id(actor_uid)
    if email_verified is not True:
        raise PermissionError('Verify your email before accepting a team invitation')
    digest = _token_hash(token)
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        now = _now()
        row = c.execute('''SELECT id,workspace,email,role,created_by FROM workspace_invites
            WHERE token_hash=? AND status='pending' AND expires>?''', (digest, now)).fetchone()
        if not row:
            raise ValueError('Invitation is invalid or expired')
        iid, wid, email, role, creator = row
        user = c.execute('SELECT email FROM users WHERE id=?', (actor_uid,)).fetchone()
        if not user or user[0].strip().lower() != email:
            raise PermissionError('Sign in with the verified email invited to this workspace')
        try:
            inviter = _member(c, creator, wid, 'members.manage')
            _shared(inviter); _grantable(inviter['role'], role)
        except PermissionError as exc:
            raise ValueError('Invitation is invalid or expired') from exc
        if c.execute('SELECT 1 FROM workspace_members WHERE workspace=? AND uid=?', (wid, actor_uid)).fetchone():
            raise ValueError('This account is already a workspace member')
        count = c.execute('SELECT count(*) FROM workspace_members WHERE workspace=?', (wid,)).fetchone()[0]
        if count >= _limit('MAX_WORKSPACE_MEMBERS', 50, 500):
            raise ValueError('Workspace member limit reached')
        c.execute('INSERT INTO workspace_members VALUES(?,?,?,?)', (wid, actor_uid, role, now))
        changed = c.execute("UPDATE workspace_invites SET status='accepted',accepted_by=?,accepted_at=? WHERE id=? AND status='pending'",
                            (actor_uid, now, iid)).rowcount
        if changed != 1:
            raise ValueError('Invitation is invalid or expired')
        ensure_personal_in_transaction(c, actor_uid)
        return _member(c, actor_uid, wid)


def update_member(db, actor_uid, workspace_id, target_uid, role=None):
    _id(target_uid)
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        workspace = _member(c, actor_uid, workspace_id, 'members.manage')
        _shared(workspace)
        target = c.execute('SELECT role FROM workspace_members WHERE workspace=? AND uid=?', (workspace_id, target_uid)).fetchone()
        if not target:
            raise ValueError('Workspace member unavailable')
        if target_uid == workspace['owner_uid'] or target[0] == 'owner':
            raise PermissionError('Workspace ownership cannot be changed or removed')
        if workspace['role'] != 'owner' and target[0] == 'admin':
            raise PermissionError('Only the workspace owner can manage administrators')
        remove = role is None or role == 'remove'
        if not remove:
            _grantable(workspace['role'], role)
            c.execute('UPDATE workspace_members SET role=? WHERE workspace=? AND uid=?', (role, workspace_id, target_uid))
        else:
            c.execute('DELETE FROM workspace_members WHERE workspace=? AND uid=?', (workspace_id, target_uid))
        if remove or role not in ('owner', 'admin'):
            c.execute("UPDATE workspace_invites SET status='revoked' WHERE workspace=? AND created_by=? AND status='pending'",
                      (workspace_id, target_uid))
        return {'ok': True, 'removed': remove, 'uid': target_uid, 'role': None if remove else role}


def invites(db, actor_uid, workspace_id):
    with db() as c:
        _member(c, actor_uid, workspace_id, 'members.manage')
        rows = c.execute('''SELECT id,email,role,expires,created,status,created_by FROM workspace_invites
            WHERE workspace=? ORDER BY created DESC,id DESC LIMIT 200''', (workspace_id,)).fetchall()
        now = _now()
        return [dict(id=r[0], email=r[1], role=r[2], expires=r[3], created=r[4],
                     status='expired' if r[5] == 'pending' and r[3] <= now else r[5], created_by=r[6]) for r in rows]


def revoke_invite(db, actor_uid, workspace_id, invitation_id):
    _id(invitation_id)
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        workspace = _member(c, actor_uid, workspace_id, 'members.manage')
        row = c.execute('SELECT role,status FROM workspace_invites WHERE id=? AND workspace=?',
                        (invitation_id, workspace_id)).fetchone()
        if not row:
            raise ValueError('Invitation unavailable')
        if workspace['role'] != 'owner' and row[0] == 'admin':
            raise PermissionError('Only the workspace owner can manage administrator invitations')
        if row[1] == 'accepted':
            raise ValueError('This invitation was accepted; manage the member instead')
        c.execute("UPDATE workspace_invites SET status='revoked' WHERE id=? AND workspace=?", (invitation_id, workspace_id))
        return {'ok': True}
