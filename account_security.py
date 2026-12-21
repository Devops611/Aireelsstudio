"""Email ownership, one-use account recovery and shared authentication limits.

The gateway must apply its normal Origin check to all POST endpoints, use TLS in
production, and must only consume verification/reset tokens on a POST. Opening a
mail link is intentionally not an account mutation.
"""
import hashlib
import hmac
import os
import re
import secrets
import time
from urllib.parse import quote, urlsplit

import mailer

VERIFICATION_TTL = 24 * 60 * 60
RESET_TTL = 30 * 60
REQUEST_LIMIT = 3
MAX_RATE_BUCKETS = 10000
RESET_MIN_SECONDS = 0.15
VERIFY_RESPONSE = {"ok": True, "message": "If verification is needed, an account verification link will be sent."}
RESET_RESPONSE = {"ok": True, "message": "If that email is registered, a password reset link will be sent."}
LINK_ERROR = "This account link is invalid or expired. Request a new link."


def required_verification():
    return os.getenv("REQUIRE_EMAIL_VERIFICATION", "0").lower() in {"1", "true", "yes"}


def password_digest(password, salt):
    """Compatible with the existing users.password hash and per-user hex salt."""
    return hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=16384, r=8, p=1).hex()


def validate_password(password):
    if not isinstance(password, str) or not 12 <= len(password) <= 128:
        raise ValueError("Password must contain between 12 and 128 characters.")
    if "\x00" in password:
        raise ValueError("Password cannot contain a null character.")


def init(db):
    mailer.init(db)
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        c.executescript("""
        CREATE TABLE IF NOT EXISTS account_security(
            uid TEXT PRIMARY KEY REFERENCES users(id) ON DELETE CASCADE,
            email_verified INTEGER NOT NULL DEFAULT 0 CHECK(email_verified IN (0,1)),
            verified_at INTEGER NOT NULL DEFAULT 0,
            password_changed_at INTEGER NOT NULL DEFAULT 0,
            created INTEGER NOT NULL
        );
        CREATE TABLE IF NOT EXISTS account_tokens(
            digest TEXT PRIMARY KEY,
            uid TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            purpose TEXT NOT NULL CHECK(purpose IN ('verify','reset')),
            email TEXT NOT NULL,
            expires INTEGER NOT NULL,
            created INTEGER NOT NULL,
            consumed INTEGER NOT NULL DEFAULT 0 CHECK(consumed IN (0,1)),
            mail_id TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS account_tokens_user ON account_tokens(uid,purpose);
        CREATE TABLE IF NOT EXISTS auth_rate_limits(
            bucket TEXT PRIMARY KEY,
            started INTEGER NOT NULL,
            hits INTEGER NOT NULL,
            expires INTEGER NOT NULL
        );
        CREATE INDEX IF NOT EXISTS auth_rate_expiry ON auth_rate_limits(expires);
        """)


def ensure_account(c, uid):
    c.execute("""INSERT INTO account_security(uid,email_verified,verified_at,password_changed_at,created)
        VALUES(?,0,0,0,?) ON CONFLICT(uid) DO NOTHING""", (uid, int(time.time())))


def status(db, uid):
    with db() as c:
        row = c.execute("""SELECT u.email,s.email_verified,s.verified_at,s.password_changed_at
            FROM users u LEFT JOIN account_security s ON s.uid=u.id WHERE u.id=?""", (uid,)).fetchone()
    if row is None:
        raise ValueError("Account not found.")
    return {"email": row[0], "email_verified": bool(row[1]),
            "verified_at": row[2] or None, "password_changed_at": row[3] or None,
            "verification_required": required_verification()}


def is_verified(db, uid):
    with db() as c:
        row = c.execute("SELECT email_verified FROM account_security WHERE uid=?", (uid,)).fetchone()
    return bool(row and row[0])


class _AccountConnection:
    """Authorize a live account session under the shared mutation lock.

    This deliberately has no workspace requirement, so an account can recover
    from removal from its selected workspace and can create or accept another.
    """
    def __init__(self, connection, uid, session_hash):
        self._connection = connection
        self._uid = uid
        self._session_hash = session_hash
        self._active = False
        self._closed = False
        self._begin_cursor = None

    def _authorize(self):
        if self._closed:
            raise RuntimeError("Account connection is closed.")
        if self._active:
            return
        try:
            self._begin_cursor = self._connection.execute("BEGIN IMMEDIATE")
            found = self._connection.execute("""SELECT 1 FROM sessions
                WHERE token=? AND uid=? AND expires>?""",
                (self._session_hash, self._uid, int(time.time()))).fetchone()
            if found is None:
                raise PermissionError("Session expired or revoked. Sign in again.")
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
        if sql.strip().rstrip(";").strip().upper() == "BEGIN IMMEDIATE":
            return self._begin_cursor
        return self._connection.execute(sql, parameters)

    def executemany(self, sql, parameters):
        self._authorize()
        return self._connection.executemany(sql, parameters)

    def executescript(self, sql):
        for statement in sql.split(";"):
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


def session_db(db, uid, session_hash):
    """Return a DB factory that rechecks this session inside each transaction.

    Use for protected account mutations, including workspace creation/invitation
    acceptance, email resend and password change. Public token recovery uses the
    normal DB factory because its authorization is the single-use account token.
    """
    if (not isinstance(uid, str) or not 1 <= len(uid) <= 128
            or not isinstance(session_hash, str) or not re.fullmatch(r"[a-f0-9]{64}", session_hash)):
        raise PermissionError("Session expired or revoked. Sign in again.")
    return lambda: _AccountConnection(db(), uid, session_hash)


def _rate_key(key):
    if not isinstance(key, str) or not 1 <= len(key) <= 4096:
        raise ValueError("A bounded rate limit key is required.")
    return hashlib.sha256(key.encode()).hexdigest()


def _take_rate(c, key, limit, window, now):
    if (not isinstance(limit, int) or isinstance(limit, bool) or not 1 <= limit <= 1000000
            or not isinstance(window, int) or isinstance(window, bool) or not 1 <= window <= 604800):
        raise ValueError("Rate limit and window must be positive bounded integers.")
    bucket = _rate_key(key)
    c.execute("DELETE FROM auth_rate_limits WHERE expires<=?", (now,))
    row = c.execute("SELECT started,hits,expires FROM auth_rate_limits WHERE bucket=?", (bucket,)).fetchone()
    if row:
        if now < row[0] or row[1] >= limit:
            return False
        c.execute("UPDATE auth_rate_limits SET hits=hits+1 WHERE bucket=?", (bucket,))
        return True
    # Never evict an active bucket: doing so would permit a rotating-key attack
    # to reset another client's limit. New keys fail closed at the global bound.
    if c.execute("SELECT COUNT(*) FROM auth_rate_limits").fetchone()[0] >= MAX_RATE_BUCKETS:
        return False
    c.execute("INSERT INTO auth_rate_limits(bucket,started,hits,expires) VALUES(?,?,1,?)",
              (bucket, now, now + window))
    return True


def rate_limit(db, key, limit, window):
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        return _take_rate(c, key, limit, window, int(time.time()))


def _origin():
    value = os.getenv("PUBLIC_ORIGIN", "http://127.0.0.1:8000").rstrip("/")
    try:
        parsed = urlsplit(value)
        valid = (parsed.scheme in {"http", "https"} and parsed.hostname and parsed.port != 0
                 and not parsed.username and not parsed.password and not parsed.path
                 and not parsed.query and not parsed.fragment and not re.search(r"[\s\x00-\x1f\x7f]", value))
    except ValueError:
        valid = False
    if not valid or (os.getenv("STUDIO_ENV", "development").lower() == "production" and parsed.scheme != "https"):
        raise ValueError("PUBLIC_ORIGIN must be a trusted origin; production requires HTTPS.")
    return value


def _token_digest(raw_token):
    if not isinstance(raw_token, str) or not re.fullmatch(r"[A-Za-z0-9_-]{43}", raw_token):
        raise ValueError(LINK_ERROR)
    return hashlib.sha256(raw_token.encode()).hexdigest()


def _revoke_tokens(c, uid, purpose=None):
    where = "uid=?" + (" AND purpose=?" if purpose else "")
    values = (uid, purpose) if purpose else (uid,)
    for (mid,) in c.execute("SELECT mail_id FROM account_tokens WHERE " + where + " AND consumed=0", values).fetchall():
        c.execute("""UPDATE mail_outbox SET status='failed',error='Account link was superseded.',updated=?
                     WHERE id=? AND status='queued'""", (time.time(), mid))
    c.execute("UPDATE account_tokens SET consumed=1 WHERE " + where, values)


def _new_token(c, root, uid, email, purpose, raw_token, now):
    _revoke_tokens(c, uid, purpose)
    c.execute("DELETE FROM account_tokens WHERE expires<=?", (now,))
    if purpose == "verify":
        title = "Verify your AI Reels Studio email"
        text = ("Verify the email address for your AI Reels Studio account.\n\n"
                + _origin() + "/account/verify?token=" + quote(raw_token, safe="")
                + "\n\nThis link expires in 24 hours. Open it and confirm verification. "
                  "If you did not request this email, you can ignore it. Only your newest verification link works.")
        ttl = VERIFICATION_TTL
    else:
        title = "Reset your AI Reels Studio password"
        text = ("A password reset was requested for your AI Reels Studio account.\n\n"
                + _origin() + "/account/reset?token=" + quote(raw_token, safe="")
                + "\n\nThis link expires in 30 minutes. Opening it alone will not change your password. "
                  "If you did not request a reset, you can ignore this email. Only your newest reset link works.")
        ttl = RESET_TTL
    mid = mailer.enqueue(c, root, email, title, text)
    c.execute("""INSERT INTO account_tokens(digest,uid,purpose,email,expires,created,consumed,mail_id)
                 VALUES(?,?,?,?,?,?,0,?)""",
              (hashlib.sha256(raw_token.encode()).hexdigest(), uid, purpose, email, now + ttl, now, mid))


def request_verification(db, uid, root):
    token, now = secrets.token_urlsafe(32), int(time.time())
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        row = c.execute("SELECT email FROM users WHERE id=?", (uid,)).fetchone()
        if row is None:
            raise ValueError("Account not found.")
        ensure_account(c, uid)
        if c.execute("SELECT email_verified FROM account_security WHERE uid=?", (uid,)).fetchone()[0]:
            return dict(VERIFY_RESPONSE)
        if not _take_rate(c, "verify:" + uid, REQUEST_LIMIT, 3600, now):
            return dict(VERIFY_RESPONSE)
        _new_token(c, root, uid, row[0], "verify", token, now)
    return dict(VERIFY_RESPONSE)


def _link(c, digest, purpose, now):
    row = c.execute("""SELECT t.uid,t.email,u.salt,u.password FROM account_tokens t
        JOIN users u ON u.id=t.uid WHERE t.digest=? AND t.purpose=? AND t.expires>?
        AND t.consumed=0 AND t.email=u.email""", (digest, purpose, now)).fetchone()
    if row is None:
        raise ValueError(LINK_ERROR)
    return row


def verify(db, raw_token):
    digest, now = _token_digest(raw_token), int(time.time())
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        uid = _link(c, digest, "verify", now)[0]
        ensure_account(c, uid)
        c.execute("UPDATE account_security SET email_verified=1,verified_at=? WHERE uid=?", (now, uid))
        _revoke_tokens(c, uid, "verify")
    return uid


def request_reset(db, email, root):
    """Same public response for unknown, invalid, limited or unavailable mail.

    A small minimum response duration reduces the fast negative-path timing
    difference. It is not a claim of constant-time network/database behaviour.
    Delivery errors remain visible through the operator's outbox/readiness view.
    """
    started = time.monotonic()
    normalized = email.strip().lower() if isinstance(email, str) else ""
    if isinstance(email, str) and any(ord(ch) < 32 or ord(ch) == 127 for ch in email):
        normalized = ""
    token, now = secrets.token_urlsafe(32), int(time.time())
    try:
        if mailer.valid_email(normalized):
            with db() as c:
                c.execute("BEGIN IMMEDIATE")
                permitted = _take_rate(c, "reset:" + normalized, REQUEST_LIMIT, 3600, now)
                row = c.execute("SELECT id,email FROM users WHERE email=?", (normalized,)).fetchone()
                if permitted and row:
                    ensure_account(c, row[0])
                    _new_token(c, root, row[0], row[1], "reset", token, now)
    except Exception:
        # Includes encryption/configuration failures: allowing those to escape
        # only for a registered email would create an account enumeration path.
        pass
    finally:
        remaining = RESET_MIN_SECONDS - (time.monotonic() - started)
        if remaining > 0:
            time.sleep(remaining)
    return dict(RESET_RESPONSE)


def reset_password(db, raw_token, password):
    validate_password(password)
    digest = _token_digest(raw_token)
    # Scrypt runs before the write transaction. The token is checked again while
    # holding the shared DB lock, so parallel consumers cannot reuse it.
    with db() as c:
        snapshot = _link(c, digest, "reset", int(time.time()))
    salt = secrets.token_hex(16)
    hashed = password_digest(password, salt)
    now = int(time.time())
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        current = _link(c, digest, "reset", now)
        if current != snapshot:
            raise ValueError(LINK_ERROR)
        uid = current[0]
        ensure_account(c, uid)
        c.execute("UPDATE users SET salt=?,password=? WHERE id=?", (salt, hashed, uid))
        # A reset proves control of this exact current email address. It also
        # removes all prior sessions, including any created before verification.
        c.execute("""UPDATE account_security SET email_verified=1,
                  verified_at=CASE WHEN verified_at=0 THEN ? ELSE verified_at END,
                  password_changed_at=? WHERE uid=?""", (now, now, uid))
        c.execute("DELETE FROM sessions WHERE uid=?", (uid,))
        _revoke_tokens(c, uid)
    return uid


def change_password(db, uid, current, new):
    validate_password(new)
    if not isinstance(current, str) or not 1 <= len(current) <= 128:
        raise ValueError("Current password is incorrect.")
    with db() as c:
        snapshot = c.execute("SELECT salt,password FROM users WHERE id=?", (uid,)).fetchone()
    if not snapshot or not hmac.compare_digest(password_digest(current, snapshot[0]), snapshot[1]):
        raise ValueError("Current password is incorrect.")
    if hmac.compare_digest(current.encode(), new.encode()):
        raise ValueError("Choose a different password.")
    salt = secrets.token_hex(16)
    hashed = password_digest(new, salt)
    now = int(time.time())
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        row = c.execute("SELECT salt,password FROM users WHERE id=?", (uid,)).fetchone()
        if row != snapshot:
            raise ValueError("Account credentials changed. Sign in again.")
        ensure_account(c, uid)
        c.execute("UPDATE users SET salt=?,password=? WHERE id=?", (salt, hashed, uid))
        c.execute("UPDATE account_security SET password_changed_at=? WHERE uid=?", (now, uid))
        c.execute("DELETE FROM sessions WHERE uid=?", (uid,))
        _revoke_tokens(c, uid)
    return uid
