"""Encrypted, leased account-mail outbox with a private development sink.

SMTP delivery is at least once: an SMTP server may accept a message before a
worker loses its connection. Retries retain Message-ID, but exactly-once email
delivery cannot be guaranteed. No SMTP operation takes place in a DB transaction.
"""
import contextlib
import json
import os
import re
import secrets
import smtplib
import ssl
import stat
import threading
import time
from email.message import EmailMessage
from pathlib import Path

from cryptography.fernet import Fernet

EMAIL = re.compile(r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}@[A-Za-z0-9](?:[A-Za-z0-9.-]{0,251}[A-Za-z0-9])?\Z")
LEASE_SECONDS = 120
MAX_ATTEMPTS = 5


def _root(root=None):
    return Path(root or os.getenv("STUDIO_STATE", str(Path(__file__).parent / "state"))).resolve()


def _production():
    return os.getenv("STUDIO_ENV", "development").lower() == "production"


def valid_email(value):
    if not isinstance(value, str) or len(value) > 254 or not EMAIL.fullmatch(value):
        return False
    local, domain = value.rsplit("@", 1)
    return (not local.startswith(".") and not local.endswith(".") and ".." not in local
            and all(label and len(label) <= 63 and not label.startswith("-")
                    and not label.endswith("-") for label in domain.split(".")))


def configuration(root=None):
    """Internal settings. This result contains secrets; never serialize it."""
    security = os.getenv("SMTP_SECURITY", os.getenv("SMTP_TLS", "starttls")).lower()
    raw_port = os.getenv("SMTP_PORT", "465" if security == "ssl" else "587")
    try:
        port = int(raw_port)
    except (ValueError, TypeError):
        port = 0
    return {"mode": os.getenv("MAIL_MODE", "file").lower(),
            "host": os.getenv("SMTP_HOST", ""), "port": port, "security": security,
            "username": os.getenv("SMTP_USERNAME", ""),
            "password": os.getenv("SMTP_PASSWORD", ""),
            "sender": os.getenv("MAIL_FROM", os.getenv("SMTP_FROM", "")),
            "key": os.getenv("STUDIO_SECRET_KEY", ""), "root": _root(root)}


def check_configuration(root=None):
    """Offline, sanitized validation. Does not create a key or contact SMTP."""
    cfg = configuration(root)
    errors = []
    if cfg["mode"] not in {"file", "smtp"}:
        errors.append("MAIL_MODE must be file or smtp.")
    if _production() and cfg["mode"] != "smtp":
        errors.append("Production requires SMTP delivery.")
    if cfg["key"]:
        try:
            Fernet(cfg["key"].encode("ascii"))
        except (ValueError, UnicodeError):
            errors.append("STUDIO_SECRET_KEY must be a valid Fernet key.")
    elif _production():
        errors.append("Production requires STUDIO_SECRET_KEY.")
    if cfg["mode"] == "smtp":
        if not cfg["host"] or len(cfg["host"]) > 253 or re.search(r"[\s/\\\x00-\x1f\x7f]", cfg["host"]):
            errors.append("SMTP_HOST must be a valid hostname or IP address.")
        if not 1 <= cfg["port"] <= 65535:
            errors.append("SMTP_PORT must be between 1 and 65535.")
        if cfg["security"] not in {"starttls", "ssl"}:
            errors.append("SMTP_SECURITY must be starttls or ssl.")
        if bool(cfg["username"]) != bool(cfg["password"]):
            errors.append("SMTP_USERNAME and SMTP_PASSWORD must be set together.")
        if not valid_email(cfg["sender"]):
            errors.append("MAIL_FROM must be a valid email address.")
    return {"mode": cfg["mode"] if cfg["mode"] in {"file", "smtp"} else "invalid",
            "configured": not errors, "errors": errors}


def _cipher(root=None):
    cfg = configuration(root)
    if cfg["key"]:
        try:
            return Fernet(cfg["key"].encode("ascii"))
        except (ValueError, UnicodeError) as exc:
            raise ValueError("Account mail encryption is not configured.") from exc
    if _production():
        raise ValueError("Account mail encryption is not configured.")
    state = cfg["root"]
    state.mkdir(parents=True, exist_ok=True, mode=0o700)
    path = state / "mail-secret.key"
    if not path.exists() and not path.is_symlink():
        temporary = state / (".mail-secret-" + secrets.token_hex(16))
        fd = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(Fernet.generate_key())
                f.flush()
                os.fsync(f.fileno())
            try:
                # Linking a completed file avoids an empty/partial key being
                # observed by another process that wins the startup race.
                os.link(temporary, path)
            except FileExistsError:
                pass
        finally:
            temporary.unlink(missing_ok=True)
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    fd = os.open(path, flags)
    with os.fdopen(fd, "rb") as f:
        metadata = os.fstat(f.fileno())
        if not stat.S_ISREG(metadata.st_mode) or metadata.st_mode & 0o077:
            raise ValueError("The account mail key must be a private regular file.")
        key = f.read(129)
    try:
        return Fernet(key)
    except ValueError as exc:
        raise ValueError("Account mail encryption is not configured.") from exc


def init(db):
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        c.executescript("""
        CREATE TABLE IF NOT EXISTS mail_outbox(
            id TEXT PRIMARY KEY,
            payload TEXT NOT NULL,
            status TEXT NOT NULL CHECK(status IN ('queued','sending','sent','failed')),
            attempts INTEGER NOT NULL DEFAULT 0,
            max_attempts INTEGER NOT NULL DEFAULT 5,
            due DOUBLE PRECISION NOT NULL,
            lease_token TEXT NOT NULL DEFAULT '',
            lease_until DOUBLE PRECISION NOT NULL DEFAULT 0,
            created DOUBLE PRECISION NOT NULL,
            updated DOUBLE PRECISION NOT NULL,
            error TEXT NOT NULL DEFAULT ''
        );
        CREATE INDEX IF NOT EXISTS mail_outbox_due ON mail_outbox(status,due);
        """)


def enqueue(c, root, recipient, subject, text):
    """Queue inside the caller's transaction; raw content is encrypted at rest."""
    if not valid_email(recipient):
        raise ValueError("A valid recipient email is required.")
    if (not isinstance(subject, str) or not 1 <= len(subject) <= 200
            or any(ord(ch) < 32 or ord(ch) == 127 for ch in subject)):
        raise ValueError("A valid mail subject is required.")
    if not isinstance(text, str) or not 1 <= len(text) <= 50000:
        raise ValueError("A valid mail body is required.")
    if not check_configuration(root)["configured"]:
        raise ValueError("Account email delivery is not configured.")
    mid = secrets.token_hex(16)
    cfg = configuration(root)
    sender = cfg["sender"] if valid_email(cfg["sender"]) else "noreply@localhost"
    data = {"to": recipient, "subject": subject, "text": text,
            "sender": sender, "message_id": "<studio." + mid + "@" + sender.split("@")[-1] + ">"}
    payload = _cipher(root).encrypt(json.dumps(data, ensure_ascii=False).encode()).decode()
    now = time.time()
    c.execute("""INSERT INTO mail_outbox
        (id,payload,status,attempts,max_attempts,due,lease_token,lease_until,created,updated,error)
        VALUES(?,?,'queued',0,?,?,'',0,?,?,'')""", (mid, payload, MAX_ATTEMPTS, now, now, now))
    return mid


@contextlib.contextmanager
def _smtp(cfg):
    context = ssl.create_default_context()
    client = None
    def ehlo():
        code, _ = client.ehlo()
        if not 200 <= code < 300:
            raise smtplib.SMTPHeloError(code, b"SMTP greeting failed")
    try:
        if cfg["security"] == "ssl":
            client = smtplib.SMTP_SSL(cfg["host"], cfg["port"], timeout=20, context=context)
            ehlo()
        else:
            client = smtplib.SMTP(cfg["host"], cfg["port"], timeout=20)
            ehlo()
            client.starttls(context=context)
            ehlo()
        if cfg["username"]:
            client.login(cfg["username"], cfg["password"])
        yield client
    finally:
        if client is not None:
            try:
                client.quit()
            except Exception:
                try:
                    client.close()
                except Exception:
                    pass


def probe(root=None):
    """Read-only SMTP connection/auth/NOOP probe. Never submits mail."""
    check = check_configuration(root)
    if not check["configured"]:
        return {"status": "not_configured", "detail": "Account mail configuration is incomplete."}
    if check["mode"] == "file":
        return {"status": "passed", "detail": "Private file delivery is configured; no SMTP connection was opened."}
    try:
        with _smtp(configuration(root)) as client:
            code, _ = client.noop()
            if code != 250:
                raise RuntimeError("SMTP probe failed")
    except Exception:
        return {"status": "failed", "detail": "SMTP connection, TLS, or authentication failed."}
    return {"status": "passed", "detail": "SMTP TLS and NOOP probe passed; configured authentication was checked. No message was sent."}


def _file_delivery(root, mid, data):
    directory = _root(root) / "mail-outbox"
    if directory.is_symlink():
        raise ValueError("Account mail sink must be private.")
    directory.mkdir(parents=True, exist_ok=True, mode=0o700)
    os.chmod(directory, 0o700)
    path = directory / (mid + ".json")
    blob = json.dumps(data, ensure_ascii=False, indent=2).encode()
    if path.exists() or path.is_symlink():
        fd = os.open(path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0))
        with os.fdopen(fd, "rb") as f:
            meta = os.fstat(f.fileno())
            if (not stat.S_ISREG(meta.st_mode) or meta.st_mode & 0o077
                    or f.read(len(blob) + 1) != blob):
                raise ValueError("Account mail sink collision.")
        return
    tmp = directory / ("." + mid + "." + secrets.token_hex(8))
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(blob)
            f.flush()
            os.fsync(f.fileno())
        try:
            os.link(tmp, path)
        except FileExistsError:
            _file_delivery(root, mid, data)
    finally:
        tmp.unlink(missing_ok=True)


def _deliver(root, mid, data):
    check = check_configuration(root)
    if not check["configured"]:
        raise ValueError("Account email delivery is not configured.")
    if check["mode"] == "file":
        _file_delivery(root, mid, data)
        return
    message = EmailMessage()
    message["From"] = data["sender"]
    message["To"] = data["to"]
    message["Subject"] = data["subject"]
    message["Message-ID"] = data["message_id"]
    message.set_content(data["text"])
    with _smtp(configuration(root)) as client:
        client.send_message(message)


def _claim(db):
    now = time.time()
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        c.execute("""UPDATE mail_outbox SET status='failed',lease_token='',lease_until=0,
                  error='Delivery attempts exhausted.',updated=?
                  WHERE status='sending' AND lease_until<=? AND attempts>=max_attempts""", (now, now))
        row = c.execute("""SELECT id,payload,attempts,max_attempts FROM mail_outbox
            WHERE attempts<max_attempts AND
            ((status='queued' AND due<=?) OR (status='sending' AND lease_until<=?))
            ORDER BY created,id LIMIT 1""", (now, now)).fetchone()
        if row is None:
            return None
        mid, payload, attempts, maximum = row
        lease = secrets.token_hex(16)
        c.execute("""UPDATE mail_outbox SET status='sending',attempts=?,lease_token=?,
                     lease_until=?,updated=?,error='' WHERE id=?""",
                  (attempts + 1, lease, now + LEASE_SECONDS, now, mid))
        return {"id": mid, "payload": payload, "lease": lease,
                "attempts": attempts + 1, "maximum": maximum}


def _finish(db, claim, success):
    now = time.time()
    if success:
        status, error, due = "sent", "", now
    else:
        status = "failed" if claim["attempts"] >= claim["maximum"] else "queued"
        error, due = "Account email delivery failed.", now + min(3600, 30 * 2 ** (claim["attempts"] - 1))
    with db() as c:
        c.execute("BEGIN IMMEDIATE")
        return c.execute("""UPDATE mail_outbox SET status=?,error=?,due=?,updated=?,
                    lease_token='',lease_until=0 WHERE id=? AND status='sending' AND lease_token=?""",
                         (status, error, due, now, claim["id"], claim["lease"])).rowcount == 1


def run_one(db, root):
    claim = _claim(db)
    if claim is None:
        return False
    success = False
    try:
        data = json.loads(_cipher(root).decrypt(claim["payload"].encode()).decode())
        _deliver(root, claim["id"], data)
        success = True
    except Exception:
        # Neither raw tokens, recipients, SMTP replies nor credentials enter DB
        # failure fields or logs. Readiness offers a separate sanitized probe.
        pass
    _finish(db, claim, success)
    return True


def run_loop(db, root, stop_event=None):
    stop_event = stop_event or threading.Event()
    while not stop_event.is_set():
        try:
            worked = run_one(db, root)
        except Exception:
            worked = False
        stop_event.wait(0.1 if worked else 1.0)


def start_worker(db, root):
    stop = threading.Event()
    thread = threading.Thread(target=run_loop, args=(db, root, stop), name="account-mail", daemon=True)
    thread.start()
    return thread, stop
