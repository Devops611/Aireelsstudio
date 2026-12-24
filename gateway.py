"""AI Reels Studio v2.7 gateway: integrated Studio workbench and media library.

Run render_worker.py independently for horizontally replicated rendering.
SQLite is local-only; PostgreSQL plus shared state is the multi-host profile.
"""
import atexit
import hashlib
import hmac
import io
import json
import logging
import mimetypes
import os
import re
import secrets
import signal
import subprocess
import sys
import threading
import time
import zipfile
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit, unquote

import agent
import account_security
import audit
import asset_store
import billing
import brand
import campaign
import content_calendar
import database
import duration_policy
import model_connections
import model_providers
import projects
import mailer
import publishing
import render_queue
import readiness
import social
import strategy
import style_catalog
import studio_analytics
import studio_drafts
import studio_media
import workspaces
import proxy_context

ROOT = Path(__file__).resolve().parent
STATE = database.state_root()
STATE.mkdir(mode=0o700, parents=True, exist_ok=True)
DB = STATE / 'accounts.sqlite'
LOG = logging.getLogger('studio.gateway')
workers = []
style_slots = threading.BoundedSemaphore(2)
media_slots = threading.BoundedSemaphore(2)
VERSION = '2.7.0'
# A 12,000-character Unicode script can appear both in script and storyboard;
# allow escaped Unicode JSON as well as the browser's compact UTF-8 encoding.
PROJECT_BODY_LIMIT = 512 * 1024
HTML = {'index.html', 'production.html', 'social.html', 'publish.html', 'calendar.html',
        'analytics.html', 'strategy.html', 'agent.html', 'campaign.html', 'brand.html', 'studio.html',
        'team.html', 'diagnostics.html', 'account.html', 'models.html', 'style-library.html', 'workbench.html'}


def db():
    return database.connect(DB)


def allowed(ip):
    return account_security.rate_limit(db, 'auth-ip:' + ip, 8, 60)


def init():
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        c.executescript('''CREATE TABLE IF NOT EXISTS users(
            id TEXT PRIMARY KEY,email TEXT UNIQUE NOT NULL,salt TEXT NOT NULL,password TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS sessions(token TEXT PRIMARY KEY,uid TEXT REFERENCES users(id),expires INTEGER);
            CREATE INDEX IF NOT EXISTS session_expiry_idx ON sessions(expires);''')
    account_security.init(db)
    workspaces.init(db)
    audit.init(db)
    readiness.init(db)


def init_all():
    database.configure(db)
    init()
    model_connections.init(db)
    social.init(db)
    # Replicated gateways must not declare another process's active work dead.
    # Uncertain legacy upload/agent actions are reviewed using the maintenance CLI.
    publishing.init(db, recover=False)
    studio_analytics.init(db)
    agent.init(db, recover=False)
    campaign.init(db)
    brand.init(db)
    render_queue.init(db)
    asset_store.init(db)
    studio_drafts.initialize(db)
    billing.mode()
    asset_store.driver()


def digest(password, salt):
    return account_security.password_digest(password, salt)


def register(email, password):
    if not isinstance(email, str) or not isinstance(password, str):
        raise ValueError('Valid email and password of 12–128 characters required')
    email = email.strip().lower()
    if not re.fullmatch(r'[^@\s]+@[^@\s]+\.[^@\s]+', email) or len(email) > 254 or not 12 <= len(password) <= 128:
        raise ValueError('Valid email and password of 12–128 characters required')
    uid, salt = secrets.token_hex(16), secrets.token_hex(16)
    account_security.validate_password(password)
    result = digest(password, salt)
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        c.execute('INSERT INTO users VALUES(?,?,?,?)', (uid, email, salt, result))
        account_security.ensure_account(c, uid)
        workspaces.ensure_personal_in_transaction(c, uid)
    return uid


def _credential_snapshot(email, password):
    if not isinstance(email, str) or not isinstance(password, str) or len(password) > 128:
        raise ValueError('Invalid credentials')
    with db() as c:
        row = c.execute('SELECT id,salt,password FROM users WHERE email=?', (email.strip().lower(),)).fetchone()
    salt = row[1] if row else '00' * 16
    result = digest(password, salt)
    if not row or not hmac.compare_digest(result, row[2]):
        raise ValueError('Invalid credentials')
    return row


def login(email, password):
    """Validate credentials for trusted callers; HTTP uses authenticate_session."""
    return _credential_snapshot(email, password)[0]


def _session_in_transaction(c, uid):
    token = secrets.token_urlsafe(32)
    now = int(time.time())
    c.execute('DELETE FROM sessions WHERE expires<=?', (now,))
    c.execute('INSERT INTO sessions VALUES(?,?,?)',
              (hashlib.sha256(token.encode()).hexdigest(), uid, now + 86400))
    return token


def authenticate_session(email, password):
    """Hash outside the lock, then atomically recheck credentials and mint.

    A password change/reset shares this write lock. An old credential snapshot
    therefore cannot mint a new session after the rotation revoked its sessions.
    """
    snapshot = _credential_snapshot(email, password)
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        current = c.execute('SELECT salt,password FROM users WHERE id=? AND email=?',
                            (snapshot[0], email.strip().lower())).fetchone()
        if current is None or current != (snapshot[1], snapshot[2]):
            raise ValueError('Invalid credentials')
        token = _session_in_transaction(c, snapshot[0])
    return snapshot[0], token


def session(uid):
    """Trusted internal/fixture helper; public sign-in must authenticate_session."""
    with db() as c:
        c.execute('BEGIN IMMEDIATE')
        return _session_in_transaction(c, uid)


def lookup(token):
    if not token or len(token) > 128:
        return None
    with db() as c:
        row = c.execute('SELECT uid FROM sessions WHERE token=? AND expires>?',
                        (hashlib.sha256(token.encode()).hexdigest(), int(time.time()))).fetchone()
    return row[0] if row else None


def is_admin(uid):
    return uid in {v.strip() for v in os.getenv('ADMIN_USER_IDS', '').split(',') if v.strip()}


def profile(uid):
    with db() as c:
        row = c.execute('SELECT email FROM users WHERE id=?', (uid,)).fetchone()
    return {'id': uid, 'email': row[0], 'is_admin': is_admin(uid), **account_security.status(db, uid)}


def workspace_billing(context, connection=db):
    account = billing.account(connection, context['billing_uid'])
    account['can_manage'] = 'billing.manage' in context['permissions']
    account['shared_pool'] = context['kind'] == 'team'
    if not account['can_manage']:
        keys = ('plan', 'balance', 'available', 'reserved', 'used', 'mode', 'can_manage', 'shared_pool')
        account = {key: account[key] for key in keys if key in account}
    return account


def overview(actor, context):
    uid = context['id']
    items = projects.listing(db, STATE, uid)
    counts = dict.fromkeys(('queued', 'rendering', 'ready', 'failed', 'cancelled'), 0)
    for p in items:
        counts[p.get('status', 'failed')] = counts.get(p.get('status', 'failed'), 0) + 1
    status = render_queue.worker_status(db)
    # Account users receive worker availability, never another tenant's job IDs,
    # hostname, PID, filesystem paths, connection URLs or provider credentials.
    safe_workers = [dict(id='worker-' + str(i+1), healthy=w['healthy'],
                         status='busy' if w['job_id'] else 'idle', last_seen=w['last_seen'])
                    for i, w in enumerate(status[-32:])]
    account = workspace_billing(context)
    return dict(version=VERSION, user=profile(actor), workspace=context,
                workspaces=workspaces.listing(db, actor), billing=account,
                queue=dict(**counts, running=counts['rendering'], workers=safe_workers,
                           healthy_workers=sum(w['healthy'] for w in status)),
                projects=items[:100], plans=billing.catalog(), storage=asset_store.summary(db, uid),
                database=database.backend(), capabilities={
                    'durable_queue': True, 'parallel_workers': True,
                    'billing_mode': account['mode'], 'live_billing': False,
                    'live_publishing': os.getenv('ENABLE_LIVE_PUBLISH') == '1',
                    'ai_director_configured': bool(os.getenv('OPENAI_API_KEY') and os.getenv('OPENAI_MODEL')),
                    'timezone': os.getenv('STUDIO_TIMEZONE', 'Asia/Dhaka'),
                })


def shutdown_workers():
    for process in workers:
        if process.poll() is None:
            process.terminate()
    for process in workers:
        try:
            process.wait(timeout=8)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait(timeout=5)


def start_workers():
    count = int(os.getenv('LOCAL_RENDER_WORKERS', '1'))
    if not 0 <= count <= 8:
        raise ValueError('LOCAL_RENDER_WORKERS must be 0–8')
    for _ in range(count):
        workers.append(subprocess.Popen([sys.executable, str(ROOT / 'render_worker.py')],
                                        env={**os.environ, 'STUDIO_STATE': str(STATE)},
                                        stdin=subprocess.DEVNULL))


atexit.register(shutdown_workers)


class Handler(BaseHTTPRequestHandler):
    protocol_version = 'HTTP/1.0'

    def setup(self):
        super().setup()
        self.connection.settimeout(30)

    def log_message(self, fmt, *args):
        # OAuth query strings can contain sensitive one-use codes. Log only the
        # request path, status via route-specific errors, not raw request targets.
        LOG.info('%s %s %s', self.client_address[0], self.command, urlsplit(self.path).path)

    def end_headers(self):
        self.send_header('X-Frame-Options', 'DENY')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('X-Content-Type-Options', 'nosniff')
        self.send_header('Content-Security-Policy', "default-src 'self'; script-src 'self' 'unsafe-inline'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; media-src 'self' https: http://127.0.0.1:* http://localhost:* blob:; connect-src 'self'; base-uri 'none'; form-action 'self'; frame-ancestors 'none'")
        super().end_headers()

    def token(self):
        cookie = SimpleCookie()
        try:
            cookie.load(self.headers.get('Cookie', ''))
        except CookieError:
            return ''
        return cookie['studio'].value if 'studio' in cookie else ''

    def reply(self, status, data, kind='application/json; charset=utf-8', cookie=None, headers=None):
        self.send_response(status)
        self.send_header('Content-Type', kind)
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Content-Length', str(len(data)))
        if cookie is not None:
            self.send_header('Set-Cookie', 'studio=' + cookie + '; Path=/; HttpOnly; SameSite=Lax; ' +
                             ('Secure; ' if os.getenv('SECURE_COOKIE') == '1' else '') +
                             ('Max-Age=86400' if cookie else 'Max-Age=0'))
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        if self.command != 'HEAD':
            self.wfile.write(data)

    def js(self, status, value, cookie=None):
        self.reply(status, json.dumps(value, ensure_ascii=False, allow_nan=False).encode(), cookie=cookie)

    def body(self, limit=50000):
        if not 0 < self.length <= limit:
            raise ValueError('Invalid request size')
        raw = self.rfile.read(self.length)
        if len(raw) != self.length:
            raise ValueError('Incomplete request')
        return raw

    def json_body(self, limit=50000):
        value = json.loads(self.body(limit), parse_constant=lambda value: (_ for _ in ()).throw(ValueError('Finite numbers required')))
        if not isinstance(value, dict):
            raise ValueError('Expected a JSON object')
        return value

    def file(self, path):
        if not path.is_file() or path.is_symlink():
            return self.js(404, {'error': 'Not found'})
        size = path.stat().st_size
        start, end, code = 0, size-1, 200
        byte_range = self.headers.get('Range')
        if byte_range:
            match = re.fullmatch(r'bytes=(\d*)-(\d*)', byte_range)
            if not match or not (match[1] or match[2]) or not size:
                return self.reply(416, b'', 'text/plain', headers={'Content-Range': f'bytes */{size}'})
            if match[1]:
                start = int(match[1])
                end = min(int(match[2]) if match[2] else end, end)
            else:
                suffix = int(match[2])
                if suffix <= 0:
                    return self.reply(416, b'', 'text/plain', headers={'Content-Range': f'bytes */{size}'})
                start = max(0, size-suffix)
            if start > end or start >= size:
                return self.reply(416, b'', 'text/plain', headers={'Content-Range': f'bytes */{size}'})
            code = 206
        self.send_response(code)
        self.send_header('Content-Type', mimetypes.guess_type(path.name)[0] or 'application/octet-stream')
        self.send_header('Cache-Control', 'private, no-store')
        self.send_header('Accept-Ranges', 'bytes')
        self.send_header('Content-Length', str(max(0, end-start+1)))
        if code == 206:
            self.send_header('Content-Range', f'bytes {start}-{end}/{size}')
        self.end_headers()
        if self.command != 'HEAD':
            with path.open('rb') as f:
                f.seek(start)
                remaining = end-start+1
                while remaining > 0:
                    chunk = f.read(min(1024*1024, remaining))
                    if not chunk:
                        break
                    self.wfile.write(chunk)
                    remaining -= len(chunk)

    def do_GET(self):
        self.handle_request()

    def do_HEAD(self):
        self.handle_request()

    def do_POST(self):
        self.handle_request()

    def html(self, name, scoped=False):
        data = (ROOT / name).read_text()
        if scoped:
            data = data.replace('<head>', '<head><script src="/workspace-context.js"></script>', 1)
            # Older creator pages omit a head element.
            if '/workspace-context.js' not in data:
                data = data.replace('<html', '<html', 1)
                pos = data.find('>', data.lower().find('<html')) + 1
                data = data[:pos] + '<script src="/workspace-context.js"></script>' + data[pos:]
        return self.reply(200, data.encode(), 'text/html; charset=utf-8')

    def event(self, action, workspace='', object_id=''):
        audit.record(db, getattr(self, 'actor', ''), workspace, action, object_id)

    def bridge_kit(self):
        # A fixed source-only kit: no state, tokens, provider keys or environment.
        names = ('model_providers.py', 'scripts/gpu_bridge.py', 'scripts/model_doctor.py',
                 'docs/LOCAL_MODELS.md', 'docs/KAGGLE_BRIDGE.md', 'docs/GPU_GUIDE_BN.md',
                 'notebooks/Kaggle-GPU-Bridge.ipynb')
        stream = io.BytesIO()
        with zipfile.ZipFile(stream, 'w', zipfile.ZIP_DEFLATED) as archive:
            for name in names:
                source = ROOT / name
                if not source.is_file() or source.is_symlink():
                    return self.js(503, {'error': 'The GPU bridge kit is unavailable in this deployment.'})
                archive.writestr('AI-Reels-Studio-GPU-Bridge/' + name, source.read_bytes())
        return self.reply(200, stream.getvalue(), 'application/zip', headers={
            'Content-Disposition': 'attachment; filename="AI-Reels-Studio-v2.4-GPU-Bridge.zip"'})

    def handle_request(self):
        try:
            path = urlsplit(self.path).path
            read = self.command in ('GET', 'HEAD')
            post = self.command == 'POST'
            lengths = self.headers.get_all('Content-Length', [])
            if len(lengths) > 1 or self.headers.get('Transfer-Encoding'):
                return self.js(400, {'error': 'Use one Content-Length header'})
            self.length = int(lengths[0]) if lengths else 0
            if not 0 <= self.length <= 100*1024*1024:
                return self.js(413, {'error': 'Request too large'})
            if path == '/healthz' and read:
                return self.js(200, {'ok': True, 'version': VERSION})
            if path == '/readyz' and read:
                with db() as c:
                    c.execute('SELECT 1').fetchone()
                return self.js(200, {'ok': True, 'database': database.backend()})
            if path == '/api/billing/webhook' and post:
                return self.js(200, billing.webhook(db, self.body(256000), self.headers.get('Stripe-Signature', '')))
            if path in ('/api/model-bridge/poll', '/api/model-bridge/heartbeat', '/api/model-bridge/complete'):
                if not post:
                    return self.js(405, {'error': 'Use POST for the GPU bridge.'})
                authorization = self.headers.get_all('Authorization', [])
                if len(authorization) != 1 or not authorization[0].startswith('Bearer ') or len(authorization[0]) > 256:
                    return self.js(403, {'error': 'A valid GPU bridge token is required.', 'code': 'bridge_unauthorized'})
                token = authorization[0][7:]
                operation = {'poll': model_connections.bridge_poll,
                             'heartbeat': model_connections.bridge_heartbeat,
                             'complete': model_connections.bridge_complete}[path.rsplit('/', 1)[1]]
                # Bridge tokens are their own narrow authority. Browser cookies,
                # Origin exceptions and arbitrary workspace IDs cannot grant it.
                return self.js(200, operation(db, token, self.json_body(128*1024), root=STATE))
            if post and self.headers.get('Origin') != os.getenv('PUBLIC_ORIGIN', 'http://127.0.0.1:8000').rstrip('/'):
                return self.js(403, {'error': 'Origin rejected'})
            actor = self.actor = lookup(self.token())
            session_hash = hashlib.sha256(self.token().encode()).hexdigest()
            public_assets = ('/studio.css', '/account.css', '/account.js', '/workspace-context.js', '/manage.js', '/publishing.js', '/connections.js',
                             '/creator.js', '/production.js', '/video-duration.js', '/models.js', '/model-route.js',
                             '/style-library.js', '/style-library.css', '/style-library-client.js',
                             '/workbench.js', '/workbench.css', '/workbench-model.js',
                             '/ai-chat.js', '/ai-chat.css', '/live-preview.js')
            if read and path in public_assets:
                return self.file(ROOT / path.lstrip('/'))
            if read and path in ('/account/verify', '/account/reset', '/invite.html'):
                return self.html('invite.html' if path == '/invite.html' else 'account-link.html')
            if path in ('/auth/register', '/auth/login', '/auth/logout', '/auth/forgot', '/auth/verify', '/auth/reset') and post:
                if path != '/auth/logout' and not allowed(proxy_context.client_ip(self.client_address[0], self.headers)):
                    return self.js(429, {'error': 'Too many attempts; try again in a minute'})
                x = self.json_body(4096)
                if path == '/auth/logout':
                    with db() as c:
                        c.execute('BEGIN IMMEDIATE')
                        c.execute('DELETE FROM sessions WHERE token=?', (session_hash,))
                    self.event('account.sign_out')
                    return self.js(200, {'ok': True}, '')
                if path == '/auth/forgot':
                    return self.js(200, account_security.request_reset(db, x.get('email'), STATE))
                if path == '/auth/verify':
                    self.actor = account_security.verify(db, x.get('token'))
                    self.event('account.email_verified')
                    return self.js(200, {'ok': True, 'message': 'Email verified. You can return to your workspace.'})
                if path == '/auth/reset':
                    self.actor = account_security.reset_password(db, x.get('token'), x.get('password'))
                    self.event('account.password_reset')
                    return self.js(200, {'ok': True, 'message': 'Password updated. All sessions were signed out. Sign in with your new password.'}, '')
                if path.endswith('register'):
                    register(x.get('email'), x.get('password'))
                actor, authenticated_token = authenticate_session(x.get('email'), x.get('password'))
                self.actor = actor
                verification_queued = False
                if path.endswith('register'):
                    try:
                        account_security.request_verification(db, actor, STATE)
                        verification_queued = True
                    except Exception:
                        LOG.error('Verification mail could not be queued for a new account')
                self.event('account.registered' if path.endswith('register') else 'account.signed_in')
                return self.js(200, {'ok': True, 'verification_queued': verification_queued,
                                     'email_verified': account_security.is_verified(db, actor),
                                     'verification_required': account_security.required_verification()}, authenticated_token)
            if not actor:
                if read and path in ('/', '/login.html'):
                    return self.html('login.html')
                return self.js(401, {'error': 'Sign in required'})
            if path == '/auth/me' and read:
                return self.js(200, profile(actor))
            if path == '/api/account' and read:
                with db() as c:
                    count = c.execute('SELECT count(*) FROM sessions WHERE uid=? AND expires>?', (actor, int(time.time()))).fetchone()[0]
                return self.js(200, dict(**profile(actor), active_sessions=count, mail_mode=os.getenv('MAIL_MODE', 'file')))
            if path == '/auth/resend-verification' and post:
                self.json_body(4096)
                if not account_security.rate_limit(db, 'resend-ip:'+proxy_context.client_ip(self.client_address[0], self.headers), 8, 60):
                    return self.js(429, {'error': 'Too many requests; try again in a minute'})
                result = account_security.request_verification(account_security.session_db(db, actor, session_hash), actor, STATE)
                self.event('account.verification_requested')
                return self.js(200, result)
            if path == '/auth/change-password' and post:
                if not allowed(proxy_context.client_ip(self.client_address[0], self.headers)):
                    return self.js(429, {'error': 'Too many attempts; try again in a minute'})
                x = self.json_body(4096)
                account_security.change_password(account_security.session_db(db, actor, session_hash), actor, x.get('current_password'), x.get('password'))
                self.event('account.password_changed')
                return self.js(200, {'ok': True, 'message': 'Password changed. Sign in again on each device.'}, '')
            if path == '/billing.html' and read:
                return self.reply(302, b'', headers={'Location': '/dashboard#billing'})
            if read and (path in ('/', '/studio', '/dashboard', '/creator', '/models', '/style-library', '/login.html') or path.lstrip('/') in HTML):
                name = 'workbench.html' if path in ('/', '/studio', '/login.html') else 'studio.html' if path == '/dashboard' else 'index.html' if path == '/creator' else 'models.html' if path == '/models' else 'style-library.html' if path == '/style-library' else path.lstrip('/')
                return self.html(name, scoped=name not in ('account.html', 'diagnostics.html'))
            if read and path == '/studio.js':
                return self.file(ROOT / 'studio.js')
            if account_security.required_verification() and not account_security.is_verified(db, actor):
                return self.js(403, {'error': 'Verify your email in Account settings before using the workspace.', 'code': 'verification_required'})

            # Account identity is distinct from the workspace selected by this session.
            # Recovery, sign-out, selection and admin controls remain available if a
            # member was removed from the previously selected workspace.
            if path == '/api/workspaces' and read:
                try:
                    current, selection_error = workspaces.resolve(db, actor, session_hash), None
                except PermissionError as exc:
                    current, selection_error = None, str(exc)
                return self.js(200, {'items': workspaces.listing(db, actor), 'current': current, 'selection_error': selection_error})
            if path == '/api/workspaces/current' and read:
                return self.js(200, workspaces.resolve(db, actor, session_hash))
            if path in ('/api/workspaces/create', '/api/workspaces/switch', '/api/workspaces/accept') and post:
                x = self.json_body(4096)
                if path.endswith('/create'):
                    result = workspaces.create(account_security.session_db(db, actor, session_hash), actor, x.get('name'))
                    action = 'workspace.created'
                elif path.endswith('/switch'):
                    result = workspaces.switch(db, actor, session_hash, x.get('workspace'))
                    action = 'workspace.selected'
                else:
                    if not account_security.rate_limit(db, 'invite-accept:'+actor, 10, 60):
                        return self.js(429, {'error': 'Too many invitation attempts; try again shortly'})
                    result = workspaces.accept(account_security.session_db(db, actor, session_hash), actor, x.get('token'), account_security.is_verified(db, actor))
                    action = 'workspace.invite_accepted'
                self.event(action, result['id'])
                return self.js(201 if path.endswith('/create') else 200, result)
            if path.startswith('/api/admin'):
                if not is_admin(actor):
                    raise PermissionError('Administrator access required')
                if path == '/api/admin/readiness' and read:
                    return self.js(200, readiness.report(db, STATE))
                if path == '/api/admin/readiness/run' and post:
                    x = self.json_body(4096)
                    if not account_security.rate_limit(db, 'diagnostic:'+actor, 6, 60):
                        return self.js(429, {'error': 'Diagnostic limit reached; try again in a minute'})
                    result = readiness.run(db, STATE, actor, x.get('probe', 'all'))
                    self.event('diagnostic.checked', object_id=result.get('id', ''))
                    return self.js(200, result)
                if path == '/api/admin/audit' and read:
                    return self.js(200, audit.listing(db))
                if path == '/api/admin' and read:
                    result = billing.admin_summary(db)
                    result.update(queue=render_queue.summary(db), storage=asset_store.summary(db), database=database.backend())
                    with db() as c:
                        result['accounts_count'] = c.execute('SELECT COUNT(*) FROM users').fetchone()[0]
                        result['workspace_count'] = c.execute('SELECT COUNT(*) FROM studio_workspaces').fetchone()[0]
                        result['users'] = [dict(id=r[0], email=r[1], plan=r[2] or 'free', balance=r[3] or 0,
                                                reserved=r[4] or 0, used=r[5] or 0) for r in c.execute(
                            'SELECT u.id,u.email,b.plan,b.balance,b.held,b.used FROM users u '
                            'LEFT JOIN billing_accounts b ON b.uid=u.id ORDER BY u.email LIMIT 500').fetchall()]
                    result['accounts'] = result['users']
                    return self.js(200, result)
                return self.js(404, {'error': 'Not found'})

            context = workspaces.resolve(db, actor, session_hash)
            uid = context['id']
            supplied = self.headers.get('X-Workspace-ID')
            if supplied and supplied != uid:
                return self.js(409, {'error': 'Workspace changed in another tab. Reload before continuing.', 'code': 'workspace_changed'})
            if post and context['kind'] == 'team' and not supplied:
                return self.js(409, {'error': 'Select the workspace before this action.', 'code': 'workspace_header_required'})

            def scope(permission='content.write'):
                if permission not in context['permissions']:
                    raise PermissionError('Your workspace role does not permit this action')
                return workspaces.scoped_db(db, actor, uid, permission, session_hash=session_hash)

            def model_generation(request):
                with scope()():
                    pass
                if request.get('provider', 'template') != 'connection':
                    return {}
                generate, metadata, check = model_connections.bind(
                    db, actor, uid, request, session_hash=session_hash, root=STATE)
                return {'generate': generate, 'model_source': metadata, 'check_current': check}

            if path == '/api/studio/drafts':
                if urlsplit(self.path).query:
                    raise ValueError('Draft listing does not accept query parameters')
                if read:
                    return self.js(200, studio_drafts.list_drafts(scope('read'), uid))
                if post:
                    body = self.json_body(PROJECT_BODY_LIMIT)
                    result = studio_drafts.save_draft(scope(), uid, body)
                    self.event('studio.draft_saved', uid, result['id'])
                    return self.js(200 if body.get('id') else 201, result)
                return self.js(405, {'error': 'Use GET or POST for Studio drafts'})
            if path.startswith('/api/studio/drafts/'):
                if not read:
                    return self.js(405, {'error': 'Use GET to open a Studio draft'})
                match = re.fullmatch(r'/api/studio/drafts/([0-9a-f]{32})', path)
                if not match or urlsplit(self.path).query:
                    raise ValueError('Invalid Studio draft request')
                return self.js(200, studio_drafts.get_draft(scope('read'), uid, match[1]))
            if path == '/api/studio/media':
                if urlsplit(self.path).query:
                    raise ValueError('Media listing does not accept query parameters')
                if read:
                    with scope('read')():
                        return self.js(200, studio_media.listing(STATE, uid))
                if not post:
                    return self.js(405, {'error': 'Use GET or POST for Studio media'})
                connection = scope()
                if not media_slots.acquire(blocking=False):
                    return self.js(429, {'error': 'Media import is busy; try again shortly'})
                try:
                    name = unquote(self.headers.get('X-File-Name', 'Imported media'), errors='strict')
                    kind = self.headers.get('X-Media-Kind', 'auto')
                    result = studio_media.upload(STATE, uid, self.body(100*1024*1024), name, kind, authorize=connection)
                    self.event('studio.media_imported', uid, result['id'])
                    return self.js(201, result)
                finally:
                    media_slots.release()
            if path.startswith('/media/'):
                if not read:
                    return self.js(405, {'error': 'Use GET to preview Studio media'})
                match = re.fullmatch(r'/media/([0-9a-f]{32})/content', path)
                if not match or urlsplit(self.path).query:
                    raise ValueError('Invalid Studio media request')
                try:
                    with scope('read')():
                        source = studio_media.path(STATE, uid, match[1])
                    return self.file(source)
                except FileNotFoundError:
                    return self.js(404, {'error': 'Media is unavailable in this workspace'})

            if path == '/api/style-library' or path.startswith('/api/style-library/'):
                if not read:
                    return self.js(405, {'error': 'The style library is read-only. Use GET.'})
                with scope('read')():
                    pass
                raw_query = urlsplit(self.path).query
                if len(raw_query) > 2048:
                    raise ValueError('Style search query is too long')
                query = parse_qs(raw_query, keep_blank_values=True, strict_parsing=True, max_num_fields=4) if raw_query else {}
                if path != '/api/style-library':
                    if query or not re.fullmatch(r'/api/style-library/[1-9][0-9]{0,2}', path):
                        raise ValueError('Use a style recipe ID from 1 to 630')
                    return self.js(200, style_catalog.get_style(int(path.rsplit('/', 1)[1])))
                if set(query) - {'q', 'family', 'page', 'limit'} or any(len(values) != 1 for values in query.values()):
                    raise ValueError('Use one value for each style search parameter')
                def search_number(key, default):
                    value = query.get(key, [str(default)])[0]
                    if not re.fullmatch(r'[1-9][0-9]{0,3}', value):
                        raise ValueError('Invalid style search '+key)
                    return int(value)
                return self.js(200, style_catalog.search(
                    query=query.get('q', [''])[0], family=query.get('family', [''])[0],
                    page=search_number('page', 1), limit=search_number('limit', 12)))

            guides = {'/guides/local-models': 'LOCAL_MODELS.md',
                      '/guides/kaggle': 'KAGGLE_BRIDGE.md', '/guides/gpu-bn': 'GPU_GUIDE_BN.md'}
            if path in guides and read:
                with scope('read')():
                    pass
                return self.file(ROOT / 'docs' / guides[path])
            if path == '/api/models/bridge-kit' and read:
                with scope('read')():
                    pass
                return self.bridge_kit()
            if path == '/api/models/capabilities' and read:
                with scope('read')():
                    pass
                return self.js(200, model_providers.catalog())
            if path == '/api/models/connections':
                if read:
                    return self.js(200, {'connections': model_connections.list_connections(
                        db, actor, uid, session_hash=session_hash, root=STATE)})
                if post:
                    result = model_connections.save_connection(db, actor, uid, self.json_body(24000),
                                                               session_hash=session_hash, root=STATE)
                    self.event('model.connection_saved', uid, result['id'])
                    return self.js(200, {'connection': result})
            if path == '/api/models/route':
                if read:
                    return self.js(200, {'route': model_connections.route(db, actor, uid, session_hash=session_hash),
                                        'server_default_available': bool(os.getenv('OPENAI_API_KEY') and os.getenv('OPENAI_MODEL'))})
                if post:
                    result = model_connections.set_route(db, actor, uid, self.json_body(4096), session_hash=session_hash)
                    self.event('model.route_updated', uid)
                    return self.js(200, {'route': result})
            if path == '/api/models/action' and post:
                x = self.json_body(8192)
                result = model_connections.action(db, actor, uid, x, session_hash=session_hash, root=STATE)
                self.event('model.connection_action', uid, x.get('id', ''))
                return self.js(200, result)
            if path == '/api/creator/library' and read:
                with scope('read')():
                    pass
                import creator_library
                return self.js(200, creator_library.catalog())
            if path == '/api/wan/status' and read:
                with scope('read')():
                    pass
                wan_url = (parse_qs(urlsplit(self.path).query).get('url') or [''])[0].strip()
                if not wan_url:
                    return self.js(200, {
                        'ok': False,
                        'ready': False,
                        'model': '',
                        'gpus': 0,
                        'error': '',
                        'server_url': '',
                        'jobs': [],
                    })
                import ai_assistant
                return self.js(200, ai_assistant.wan_status(wan_url))
            if path == '/api/models/auto-detect' and post:
                with scope('read')():
                    pass
                import ai_assistant
                x = self.json_body(4096)
                result = ai_assistant.auto_detect(
                    str(x.get('base_url') or ''),
                    str(x.get('api_key') or ''),
                )
                return self.js(200, result)
            if path == '/api/director/system-status' and read:
                with scope('read')():
                    pass
                import ai_assistant
                return self.js(200, ai_assistant.system_status(db, uid))
            if path == '/api/director/create-video' and post:
                with scope('content.write')():
                    pass
                x = self.json_body(64000)
                job = projects.submit(db, STATE, uid, x)
                self.event('project.queued', uid, job['id'])
                return self.js(202, {'job': job})
            if path == '/api/director/schedule-youtube' and post:
                x = self.json_body(16000)
                connection = scope('publish.write' if x.get('consent') is True else 'content.write')
                if not projects.ready(connection, STATE, uid, x.get('project')):
                    raise ValueError('Completed video required before scheduling to YouTube.')
                import ai_assistant
                result = ai_assistant.schedule_youtube(connection, STATE, uid, actor, x)
                self.event('publish.created', uid)
                return self.js(201, result)
            if path == '/api/director/chat' and post:
                with scope('read')():
                    pass
                import ai_assistant
                x = self.json_body(32000)
                result = ai_assistant.chat(
                    messages=x.get('messages') or [],
                    context=x.get('context') if isinstance(x.get('context'), dict) else None,
                    base_url=str(x.get('base_url') or ''),
                    model=str(x.get('model') or ''),
                    adapter=str(x.get('adapter') or 'openai'),
                    api_key=str(x.get('api_key') or ''),
                )
                return self.js(200, result)

            if path == '/api/workspaces/members' and read:
                return self.js(200, {'workspace': context, 'members': workspaces.members(db, actor, uid), 'invites': workspaces.invites(db, actor, uid)})
            if path == '/api/workspaces/audit' and read:
                workspaces.require(db, actor, uid, 'members.manage')
                return self.js(200, audit.listing(db, uid))
            if path in ('/api/workspaces/invite', '/api/workspaces/member', '/api/workspaces/revoke-invite') and post:
                x = self.json_body(4096)
                connection = scope('members.manage')
                if path.endswith('/invite'):
                    result = workspaces.invite(connection, actor, uid, x.get('email'), x.get('role'))
                    self.event('workspace.invitation_created', uid, result['id'])
                    return self.js(201, result)
                if path.endswith('/member'):
                    workspaces.update_member(connection, actor, uid, x.get('member'), x.get('role'))
                    self.event('workspace.member_changed', uid, x.get('member', ''))
                else:
                    workspaces.revoke_invite(connection, actor, uid, x.get('id'))
                    self.event('workspace.invitation_revoked', uid, x.get('id', ''))
                return self.js(200, {'ok': True})
            if path == '/api/overview' and read:
                return self.js(200, overview(actor, context))
            if path == '/api/video/capabilities' and read:
                return self.js(200, {
                    'max_duration_seconds': duration_policy.MAX_VIDEO_SECONDS,
                    'min_duration_seconds': 1,
                    'max_script_characters': duration_policy.MAX_SCRIPT_CHARS,
                    'max_scenes': duration_policy.MAX_SCENES,
                    'max_scene_characters': duration_policy.MAX_SCENE_CHARS,
                    'fps': duration_policy.FPS,
                    'default_duration_seconds': 30,
                    'pacing_modes': ['exact', 'natural'],
                    'default_pacing_mode': 'natural',
                    'style_library': {'recipe_count': 630, 'selection_modes': ['reference', 'palette'],
                                      'native_recipe_geometry': False},
                    'studio': {'drafts': True, 'media_upload': True, 'generative_video': False,
                               'aspect_ratios': ['9:16'], 'independent_audio_clips': False,
                               'source_audio': 'muted'},
                })
            if path == '/api/script/prepare' and post:
                x = self.json_body(PROJECT_BODY_LIMIT)
                with scope()():
                    pass
                return self.js(200, projects.prepare_script(x, STATE, uid))
            if path == '/api/billing' and read:
                return self.js(200, workspace_billing(context))
            if path in ('/api/billing/sandbox', '/api/billing/checkout', '/api/billing/portal') and post:
                x = self.json_body(4096)
                connection = scope('billing.manage')
                if path.endswith('/portal'):
                    result = billing.portal(connection, context['billing_uid'])
                else:
                    fn = billing.sandbox_switch if path.endswith('/sandbox') else billing.checkout
                    result = fn(connection, context['billing_uid'], x.get('plan'))
                self.event('billing.'+path.rsplit('/', 1)[1], uid)
                return self.js(200, result)
            if path in ('/api/quote', '/api/projects/quote') and post:
                return self.js(200, projects.quote(STATE, uid, self.json_body(PROJECT_BODY_LIMIT)))
            if path == '/api/projects':
                if read:
                    return self.js(200, projects.listing(db, STATE, uid))
                result = projects.submit(scope(), STATE, uid, self.json_body(PROJECT_BODY_LIMIT), self.headers.get('Idempotency-Key'))
                self.event('render.queued', uid, result['id'])
                return self.js(201, result)
            if path == '/api/batch' and post:
                x = self.json_body(PROJECT_BODY_LIMIT)
                result = projects.submit_batch(scope(), STATE, uid, x, **model_generation(x))
                self.event('render.batch_queued', uid)
                return self.js(201, result)
            if path in ('/api/retry', '/api/jobs/action') and post:
                x = self.json_body(4096)
                pid = projects.valid_id(x.get('id'))
                action = 'retry' if path == '/api/retry' else x.get('action')
                if action == 'retry':
                    result = projects.retry(scope(), STATE, uid, pid)
                elif action == 'cancel':
                    result = render_queue.cancel(scope(), uid, pid)
                else:
                    raise ValueError('Choose retry or cancel')
                self.event('render.'+action, uid, pid)
                return self.js(202 if action == 'retry' else 200, result)
            if path == '/api/plan' and post:
                import director
                x = self.json_body(20000)
                options = model_generation(x)
                result = director.plan(x, generate=options.get('generate'))
                if options:
                    result['model_source'] = options['check_current']()
                else:
                    with scope()():
                        pass
                return self.js(200, result)
            if path == '/api/styles':
                if read:
                    return self.js(200, projects.list_styles(STATE, uid))
                connection = scope()
                if not style_slots.acquire(blocking=False):
                    return self.js(429, {'error': 'Reference analysis is busy; try again shortly'})
                try:
                    result = projects.save_style(STATE, uid, self.body(100*1024*1024),
                        self.headers.get('X-Style-Name', 'Reference style'), authorize=connection)
                    self.event('style.analyzed', uid, result['id'])
                    return self.js(201, result)
                finally:
                    style_slots.release()
            match = re.fullmatch(r'/styles/([0-9a-f]{32})\.json', path)
            if read and match:
                return self.file(projects.workspace(STATE, uid)/'styles'/(match[1]+'.json'))
            match = re.fullmatch(r'/projects/([0-9a-f]{32})/(video\.mp4|captions\.srt|scene-manifest\.json|project\.json)', path)
            if read and match:
                pid, name = match.groups()
                with db() as c:
                    job = c.execute('SELECT status FROM render_jobs WHERE uid=? AND id=?', (uid, pid)).fetchone()
                if job and job[0] != 'ready':
                    return self.js(409, {'error': 'Render output is not ready'})
                folder = projects.workspace(STATE, uid)
                f = folder/'projects'/pid/name
                if not f.resolve().is_relative_to(folder.resolve()):
                    return self.js(404, {'error': 'Not found'})
                if f.is_file():
                    return self.file(f)
                url = asset_store.download_url(db, STATE, uid, pid, name) if job else None
                if url:
                    return self.reply(302, b'', headers={'Location': url})
                return self.js(404, {'error': 'Not found'})
            if path == '/api/brands':
                if read:
                    return self.js(200, brand.listing(db, uid))
                result = brand.create(scope(), uid, self.json_body(16000))
                self.event('brand.created', uid, result)
                return self.js(201, {'id': result})
            if path == '/api/campaign' and read:
                return self.js(200, campaign.listing(db, uid))
            if path in ('/api/campaign', '/api/campaign/action') and post:
                x = self.json_body(16000)
                if path == '/api/campaign':
                    result = campaign.create(scope(), uid, x, **model_generation(x))
                    self.event('campaign.created', uid, result)
                    return self.js(201, {'id': result})
                campaign.action(scope(), uid, x['id'], x['action'])
                self.event('campaign.updated', uid, x['id'])
                return self.js(200, {'ok': True})
            if path == '/api/agent' and read:
                return self.js(200, agent.list_tasks(db, uid))
            if path in ('/api/agent', '/api/agent/action') and post:
                x = self.json_body(16000)
                connection = scope()
                if path == '/api/agent':
                    result = agent.create(connection, uid, x, **model_generation(x))
                    self.event('agent.created', uid)
                    return self.js(201, {'ids': result})
                agent.action(connection, STATE, None, uid, x['id'], x['action'],
                             submit=lambda owner, spec, key: projects.submit(connection, STATE, owner, spec, key))
                self.event('agent.updated', uid, x['id'])
                return self.js(200, {'ok': True})
            if path == '/api/strategy' and post:
                x = self.json_body(16000)
                result = strategy.generate(scope(), uid, x, **model_generation(x))
                with scope()():
                    pass
                return self.js(200, result)
            if path == '/api/analytics' and read:
                return self.js(200, studio_analytics.report(db, uid))
            if path in ('/api/analytics/record', '/api/analytics/sync') and post:
                x = self.json_body(4096)
                if path.endswith('/record'):
                    studio_analytics.record(scope(), uid, x['job'], x['metrics'])
                else:
                    studio_analytics.sync(scope('connections.write'), uid, x['job'])
                self.event('analytics.updated', uid, x['job'])
                return self.js(200, {'ok': True})
            if path in ('/api/calendar/plan', '/api/calendar/reschedule') and post:
                x = self.json_body()
                if path.endswith('/plan'):
                    return self.js(200, content_calendar.plan(x))
                content_calendar.reschedule(scope('publish.write'), uid, x['ids'], int(x['due']))
                self.event('publish.rescheduled', uid)
                return self.js(200, {'ok': True})
            if path == '/api/publish/providers' and read:
                return self.js(200, publishing.capabilities())
            if path == '/api/publish/preflight' and post:
                x = self.json_body(50000)
                connection = scope('content.write')
                if not projects.ready(connection, STATE, uid, x.get('project')):
                    raise ValueError('Completed video required')
                return self.js(200, publishing.preflight(connection, STATE, uid, x))
            if path == '/api/publish/draft' and post:
                x = self.json_body(20000)
                result = publishing.edit_draft(scope('content.write'), uid, x.get('id'), x)
                self.event('publish.draft_updated', uid, x.get('id'))
                return self.js(200, result)
            if path == '/api/publish' and read:
                return self.js(200, publishing.list_jobs(db, uid))
            if path == '/api/publish' and post:
                x = self.json_body()
                connection = scope('content.write' if x.get('mode') == 'draft' else 'publish.write')
                if not projects.ready(connection, STATE, uid, x.get('project')):
                    raise ValueError('Completed video required')
                result = publishing.create(connection, STATE, uid, x, actor=actor, idempotency_key=self.headers.get('Idempotency-Key'))
                self.event('publish.created', uid)
                return self.js(201, {'ids': result})
            if path == '/api/publish/action' and post:
                x = self.json_body(20000)
                publishing.action(scope('publish.write'), uid, x['id'], x['action'], root=STATE, actor=actor, options=x)
                self.event('publish.updated', uid, x['id'])
                return self.js(200, {'ok': True})
            if path == '/api/social/targets' and read:
                return self.js(200, social.targets(db, uid))
            if path == '/api/social/discover' and post:
                x = self.json_body(4096)
                if not account_security.rate_limit(db, 'social-discover:'+actor, 8, 60):
                    return self.js(429, {'error':'Destination discovery limit reached; try again in a minute'})
                result = social.discover(scope('connections.write'), uid, x.get('provider'))
                self.event('social.destinations_discovered', uid)
                return self.js(200, result)
            if path == '/api/social' and read:
                return self.js(200, social.status(db, uid))
            if path in ('/api/social/connect', '/api/social/disconnect') and post:
                x = self.json_body(4096)
                connection = scope('connections.write')
                if path.endswith('/connect'):
                    result = social.start(connection, uid, x['provider'])
                    self.event('social.authorization_started', uid)
                    return self.js(200, {'url': result})
                social.disconnect(connection, uid, x['provider'])
                self.event('social.disconnected', uid)
                return self.js(200, {'ok': True})
            if path.startswith('/social/callback/') and read:
                social.callback(scope('connections.write'), uid, path.rsplit('/', 1)[1], parse_qs(urlsplit(self.path).query))
                self.event('social.authorized', uid)
                return self.reply(200, b'<a href="/social.html">Authorization saved. Return to Social Center</a>', 'text/html; charset=utf-8')
            return self.js(404, {'error': 'Not found'})
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            self.close_connection = True
        except PermissionError as exc:
            self.js(403, {'error': str(exc)[:200], 'code': 'permission_denied'})
        except (model_connections.ModelConnectionError, model_providers.ModelProviderError) as exc:
            self.js(exc.status, {'error': str(exc), 'code': exc.code})
        except studio_drafts.ConflictError as exc:
            self.js(409, {'error': str(exc), 'code': 'draft_conflict'})
        except studio_drafts.NotFoundError as exc:
            self.js(404, {'error': str(exc), 'code': 'draft_unavailable'})
        except (ValueError, KeyError, TypeError) as exc:
            message = str(exc) if isinstance(exc, ValueError) else 'Invalid request fields'
            self.js(400, {'error': message[:300]})
        except Exception as exc:
            if database.is_integrity_error(exc):
                return self.js(400, {'error': 'Request conflicts with an existing account or operation'})
            LOG.error('Request failed: %s (%s)', urlsplit(self.path).path, type(exc).__name__)
            self.js(503, {'error': 'Service temporarily unavailable. Check server configuration or retry shortly.'})


class Server(ThreadingHTTPServer):
    daemon_threads = True
    request_queue_size = 64

    def __init__(self, *args, **kwargs):
        self.slots = threading.BoundedSemaphore(48)
        super().__init__(*args, **kwargs)

    def process_request(self, request, client_address):
        if not self.slots.acquire(blocking=False):
            request.close()
            return
        try:
            super().process_request(request, client_address)
        except Exception:
            self.slots.release()
            raise

    def process_request_thread(self, request, client_address):
        try:
            super().process_request_thread(request, client_address)
        finally:
            self.slots.release()


def main():
    logging.basicConfig(level=os.getenv('LOG_LEVEL', 'INFO'), format='%(asctime)s %(levelname)s %(name)s %(message)s')
    readiness.assert_startup(STATE)
    init_all()
    server = Server((os.getenv('BIND', '127.0.0.1'), int(os.getenv('PORT', '8000'))), Handler)
    start_workers()
    mail_worker = mailer.start_worker(db, STATE) if os.getenv('MAIL_WORKER', '1') == '1' else None
    publish_worker = publishing.worker(db, STATE) if os.getenv('PUBLISH_WORKER', '1') == '1' else None
    def stop(signum, frame):
        # HTTPServer.shutdown must run from another thread.
        threading.Thread(target=server.shutdown, daemon=True).start()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, stop)
    LOG.info('AI Reels Studio %s on %s:%s (%s)', VERSION, *server.server_address, database.backend())
    try:
        server.serve_forever(poll_interval=.2)
    finally:
        server.server_close()
        if publish_worker:
            publish_worker[1].set()
            for thread in publish_worker[0]:
                thread.join(timeout=2)
        if mail_worker:
            mail_worker[1].set()
            mail_worker[0].join(timeout=3)
        shutdown_workers()


if __name__ == '__main__':
    main()
