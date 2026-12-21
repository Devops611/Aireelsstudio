"""Bounded, redacted operational history. This is not a tamper-proof audit store."""
import logging
import re
import time
import uuid


def init(db):
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        c.execute('''CREATE TABLE IF NOT EXISTS audit_events(
            id TEXT PRIMARY KEY, actor TEXT NOT NULL, workspace TEXT NOT NULL,
            action TEXT NOT NULL, object_id TEXT NOT NULL, created INTEGER NOT NULL)''')
        c.execute('CREATE INDEX IF NOT EXISTS audit_workspace_idx ON audit_events(workspace,created)')


def record(db, actor, workspace, action, object_id=''):
    if not re.fullmatch(r'[a-z0-9_.-]{1,80}', action):
        raise ValueError('Invalid audit action')
    # Never accept request bodies, token URLs, passwords, email addresses or
    # provider exception messages as event metadata.
    object_id = object_id if isinstance(object_id, str) and re.fullmatch(r'[a-zA-Z0-9_-]{1,64}', object_id) else ''
    try:
        with db() as c:
            c.execute('INSERT INTO audit_events VALUES(?,?,?,?,?,?)',
                      (uuid.uuid4().hex, actor or '', workspace or '', action, object_id, int(time.time())))
    except Exception:
        logging.getLogger('studio.audit').error('Operational history write failed')


def listing(db, workspace=None):
    with db() as c:
        sql = 'SELECT id,actor,workspace,action,object_id,created FROM audit_events'
        rows = c.execute(sql + (' WHERE workspace=?' if workspace else '') + ' ORDER BY created DESC,id DESC LIMIT 200',
                         (workspace,) if workspace else ()).fetchall()
    return [dict(zip(('id', 'actor', 'workspace', 'action', 'object_id', 'created'), r)) for r in rows]
