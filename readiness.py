"""Observed deployment checks, explicit read-only service probes and startup guards.

Configuration is not verification. External services are contacted only by an
explicit network=True report or run(); diagnostics never send mail, create a
Stripe object, upload an S3 object, or publish a social post. A successful probe
proves only the operation named in its scope. Provider response bodies and raw
exception text are never returned, logged or placed in verification history.
"""
from __future__ import annotations

import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import time
from urllib.parse import parse_qs, urlsplit
import uuid

from cryptography.fernet import Fernet

import asset_store
import billing
import mailer
import render_queue

PROBES = ("database", "state", "renderer", "workers", "mail", "stripe",
          "storage", "oauth", "production_config")
EXTERNAL_PROBES = {"mail", "stripe", "storage"}
STATUSES = {"not_configured", "configured", "passed", "failed", "not_tested", "stale"}
VERIFY_TTL_SECONDS = 3600
NAMES = {"database": "Database query", "state": "State volume", "renderer": "Render tools",
         "workers": "Render worker heartbeats", "mail": "Account email",
         "stripe": "Stripe test billing", "storage": "S3 archive access",
         "oauth": "Social connections", "production_config": "Production configuration"}
PROVIDER_NAMES = ("youtube", "facebook", "instagram", "tiktok", "twitter", "linkedin")
FINGERPRINT_KEYS = {
    "mail": ("MAIL_MODE", "SMTP_HOST", "SMTP_PORT", "SMTP_SECURITY", "SMTP_TLS",
             "SMTP_USERNAME", "SMTP_PASSWORD", "MAIL_FROM", "SMTP_FROM", "STUDIO_SECRET_KEY", "STUDIO_ENV"),
    "stripe": ("BILLING_MODE", "STRIPE_SECRET_KEY", "STRIPE_WEBHOOK_SECRET", "STRIPE_PRICE_CREATOR",
               "STRIPE_PRICE_PRO", "STRIPE_PRICE_AGENCY"),
    "storage": ("STORAGE_DRIVER", "S3_BUCKET", "S3_ENDPOINT_URL", "AWS_REGION", "AWS_ACCESS_KEY_ID",
                "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN", "AWS_PROFILE", "AWS_ROLE_ARN",
                "AWS_WEB_IDENTITY_TOKEN_FILE", "AWS_SHARED_CREDENTIALS_FILE"),
}


def _now():
    return int(time.time())


def _check(probe, status, detail, scope="configuration", **values):
    observed = status in {"passed", "failed"} and scope != "configuration"
    return {"id": probe, "name": NAMES[probe], "status": status, "detail": detail,
            "checked_at": _now(), "verified_at": _now() if observed and status == "passed" else None,
            "scope": scope, "cached": False, **values}


def _fernet_valid(value):
    if not value:
        return False
    try:
        Fernet(value.encode("ascii"))
        return True
    except (ValueError, UnicodeError):
        return False


def _origin_valid(value):
    try:
        url = urlsplit(value)
        return (url.scheme == "https" and bool(url.hostname) and bool(url.netloc)
                and _hostname_valid(url.hostname) and url.username is None and url.password is None and not url.path
                and not url.query and not url.fragment and not re.search(r"[\s\x00-\x1f\x7f]", value)
                and (url.port is None or 1 <= url.port <= 65535))
    except (ValueError, TypeError):
        return False


def _hostname_valid(host):
    try:
        ipaddress.ip_address(host)
        return True
    except ValueError:
        pass
    try:
        ascii_host = host.encode("idna").decode("ascii").rstrip(".")
    except (UnicodeError, AttributeError):
        return False
    return (len(ascii_host) <= 253 and bool(ascii_host)
            and all(re.fullmatch(r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?", label)
                    for label in ascii_host.split(".")))


def _loopback(host):
    if host == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def validate_config(root):
    """Offline production-policy findings, including when run in development.

Passing this function validates settings only. Certificate handshakes, remote
services, backup restores and deployment behavior are separate observations.
"""
    issues = []

    def issue(code, message, severity="error"):
        issues.append({"code": code, "message": message, "severity": severity})

    if not _origin_valid(os.getenv("PUBLIC_ORIGIN", "")):
        issue("public_origin", "PUBLIC_ORIGIN must be an HTTPS origin without credentials, path, query or fragment.")
    if os.getenv("SECURE_COOKIE") != "1":
        issue("secure_cookie", "Production requires SECURE_COOKIE=1.")
    if os.getenv("REQUIRE_EMAIL_VERIFICATION") != "1":
        issue("email_verification", "Production requires REQUIRE_EMAIL_VERIFICATION=1.")
    if not _fernet_valid(os.getenv("STUDIO_SECRET_KEY", "")):
        issue("secret_key", "Production requires a valid Fernet STUDIO_SECRET_KEY.")
    if os.getenv("MAIL_MODE", "file").lower() != "smtp":
        issue("mail_mode", "Production requires MAIL_MODE=smtp.")
    else:
        mail = mailer.check_configuration(root)
        if not mail["configured"]:
            issue("smtp_configuration", "Complete the SMTP host, port, sender, authentication pair and encryption settings.")
    security = os.getenv("SMTP_SECURITY", os.getenv("SMTP_TLS", "starttls")).lower()
    if security not in {"starttls", "ssl"}:
        issue("smtp_tls", "SMTP_SECURITY must use starttls or ssl; plaintext delivery is not supported.")

    try:
        raw = os.getenv("DATABASE_URL", "")
        url = urlsplit(raw)
        valid_db = (url.scheme in {"postgres", "postgresql"} and bool(url.hostname) and _hostname_valid(url.hostname)
                    and bool(url.path.strip("/")) and not url.fragment
                    and not re.search(r"[\s\x00-\x1f\x7f]", raw)
                    and (url.port is None or 1 <= url.port <= 65535))
        if not valid_db:
            issue("database_backend", "Production requires DATABASE_URL with a PostgreSQL host and database name.")
        else:
            options = parse_qs(url.query, keep_blank_values=True)
            if any(key in options for key in ("host", "hostaddr", "service")):
                issue("database_host_override", "Use one PostgreSQL host in DATABASE_URL without host, hostaddr or service query overrides.")
            if not _loopback(url.hostname) and options.get("sslmode") != ["verify-full"]:
                issue("database_tls", "Non-loopback PostgreSQL requires sslmode=verify-full and a trusted server certificate.")
    except (ValueError, TypeError):
        issue("database_backend", "Production requires a valid PostgreSQL DATABASE_URL.")

    billing_mode = os.getenv("BILLING_MODE", "sandbox")
    if billing_mode == "sandbox":
        issue("sandbox_billing", "Production must disable billing or use the explicitly labeled Stripe test adapter; sandbox plan grants are development-only.")
    elif billing_mode not in {"stripe_test", "disabled"}:
        issue("billing_mode", "BILLING_MODE must be stripe_test or disabled for production configuration.")
    elif billing_mode == "stripe_test":
        if _stripe_check(False)["status"] != "configured":
            issue("stripe_configuration", "Stripe test billing needs a test secret, webhook signing secret and valid configured plan prices.")
        issue("test_billing_only", "Stripe billing supports test mode only; real payments are not enabled.", "warning")
    if os.getenv("STORAGE_DRIVER", "local") not in {"local", "s3"}:
        issue("storage_driver", "STORAGE_DRIVER must be local or s3.")
    elif os.getenv("STORAGE_DRIVER", "local") == "s3" and _storage_check(False)["status"] != "configured":
        issue("storage_configuration", "Configure an S3 bucket and a valid endpoint before selecting S3 storage.")
    if os.getenv("ENABLE_LIVE_PUBLISH", "0") == "1":
        issue("publishing_unverified", "Live publishing is enabled, but deployment diagnostics do not verify account permissions or publish a post.", "warning")
    import proxy_context
    for error in proxy_context.valid_config():
        issue('proxy_trust', error)
    return issues


def assert_startup(root):
    """Reject unsafe production configuration before opening HTTP or workers."""
    if os.getenv("STUDIO_ENV", "development").lower() != "production":
        return
    errors = [entry["message"] for entry in validate_config(root) if entry["severity"] == "error"]
    if errors:
        raise ValueError("Production configuration rejected: " + " ".join(errors))


def init(db):
    with db() as connection:
        connection.execute('BEGIN IMMEDIATE')
        connection.execute("""CREATE TABLE IF NOT EXISTS verification_runs(
            id TEXT PRIMARY KEY, actor TEXT NOT NULL, probe TEXT NOT NULL,
            result TEXT NOT NULL, fingerprints TEXT NOT NULL, checked_at BIGINT NOT NULL)""")
        connection.execute("CREATE INDEX IF NOT EXISTS verification_runs_time ON verification_runs(checked_at)")


def _database_check(db):
    try:
        with db() as connection:
            value = connection.execute("SELECT 1").fetchone()
            backend = getattr(connection, "dialect", "unknown")
        if not value or value[0] != 1:
            raise ValueError("Query did not return one")
        return _check("database", "passed", "SELECT 1 succeeded. This checks connectivity, not schema completeness or backup recovery.",
                      "database_read", backend=backend if backend in {"sqlite", "postgres"} else "unknown")
    except Exception:
        return _check("database", "failed", "Database connection or read query failed; inspect server-side configuration.", "database_read")


def _state_check(root):
    try:
        path = Path(root)
        if not path.is_dir():
            return _check("state", "failed", "The configured state directory does not exist.", "local_temporary_write")
        # Only a uniquely named probe file is written, then removed by the context.
        # No existing user file is opened or modified.
        with tempfile.TemporaryFile(prefix="studio-doctor-", dir=path) as handle:
            handle.write(b"studio-state-probe\n")
            handle.flush()
            os.fsync(handle.fileno())
            handle.seek(0)
            if handle.read() != b"studio-state-probe\n":
                raise ValueError("State readback did not match")
        return _check("state", "passed", "A private temporary file was written, synced, read and removed on this process's state volume. Other containers' mounts are not verified.", "local_temporary_write")
    except Exception:
        return _check("state", "failed", "The state volume could not complete a temporary write and readback.", "local_temporary_write")


def _responds(command):
    try:
        return subprocess.run(command, capture_output=True, text=True, timeout=6,
                              check=False).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return False


def _renderer_check():
    ffmpeg, ffprobe = shutil.which("ffmpeg"), shutil.which("ffprobe")
    speech = shutil.which("espeak") or shutil.which("espeak-ng")
    capabilities = {"ffmpeg": False, "ffprobe": False, "espeak": False, "flite": False}
    if ffmpeg:
        try:
            result = subprocess.run([ffmpeg, "-hide_banner", "-filters"], capture_output=True,
                                    text=True, timeout=6, check=False)
            capabilities["ffmpeg"] = result.returncode == 0
            capabilities["flite"] = result.returncode == 0 and bool(re.search(r"\bflite\b", result.stdout))
        except (OSError, subprocess.SubprocessError):
            pass
    if ffprobe:
        capabilities["ffprobe"] = _responds([ffprobe, "-version"])
    if speech:
        capabilities["espeak"] = _responds([speech, "--version"])
    working = capabilities["ffmpeg"] and capabilities["ffprobe"] and (capabilities["espeak"] or capabilities["flite"])
    detail = ("FFmpeg, FFprobe and an offline speech engine respond. No video or Bengali voice was rendered by this check."
              if working else "FFmpeg, FFprobe and eSpeak or the FFmpeg flite filter must all be available for offline rendering.")
    return _check("renderer", "passed" if working else "failed", detail,
                  "local_process", capabilities=capabilities, rendered_video_verified=False,
                  bengali_voice_verified=False)


def _worker_check(db):
    try:
        workers = render_queue.worker_status(db)
        healthy = sum(bool(worker["healthy"] and worker["last_seen"] <= _now() + 60) for worker in workers)
        return _check("workers", "passed" if healthy else "failed",
                      "A current render worker heartbeat was observed; job completion is not verified."
                      if healthy else "No healthy render worker heartbeat is currently registered.",
                      "database_read", healthy_workers=healthy, registered_workers=len(workers),
                      render_completion_verified=False)
    except Exception:
        return _check("workers", "not_tested", "The render worker registry could not be read. Initialize the application and start a worker.", "database_read")


def _mail_check(root, network):
    config = mailer.check_configuration(root)
    presence = {"smtp_host_present": bool(os.getenv("SMTP_HOST")),
                "smtp_username_present": bool(os.getenv("SMTP_USERNAME")),
                "smtp_password_present": bool(os.getenv("SMTP_PASSWORD")),
                "sender_present": bool(os.getenv("MAIL_FROM", os.getenv("SMTP_FROM", ""))),
                "encryption_key_present": bool(os.getenv("STUDIO_SECRET_KEY"))}
    extras = {"mode": config["mode"], "configuration": presence, "delivery_verified": False}
    if config["mode"] == "file" and config["configured"]:
        return _check("mail", "not_tested", "Private file delivery is selected for development. SMTP connectivity and email delivery are not tested.", **extras)
    if not config["configured"]:
        return _check("mail", "not_configured", "Account mail configuration is incomplete or invalid.", **extras)
    if not network:
        return _check("mail", "configured", "SMTP settings are present. Connectivity, TLS and authentication have not been probed.", **extras)
    try:
        result = mailer.probe(root)
        status = result.get("status")
        if status not in {"passed", "failed", "not_configured"}:
            status = "failed"
    except Exception:
        status = "failed"
    # Never pass through a provider's response or arbitrary exception string.
    detail = ("SMTP TLS and NOOP succeeded; configured authentication was checked. No email was sent."
              if status == "passed" else "SMTP connection, TLS or authentication could not be verified; no email was sent.")
    return _check("mail", status, detail, "smtp_tls_auth_noop", **extras)


def _stripe_check(network):
    mode = os.getenv("BILLING_MODE", "sandbox")
    config = {"test_secret_present": bool(os.getenv("STRIPE_SECRET_KEY")),
              "webhook_secret_present": bool(os.getenv("STRIPE_WEBHOOK_SECRET")),
              "creator_price_present": bool(os.getenv("STRIPE_PRICE_CREATOR")),
              "pro_price_present": bool(os.getenv("STRIPE_PRICE_PRO")),
              "agency_price_present": bool(os.getenv("STRIPE_PRICE_AGENCY"))}
    extras = {"mode": mode if mode in {"sandbox", "stripe_test", "disabled"} else "invalid",
              "configuration": config, "payment_verified": False, "webhook_delivery_verified": False}
    if mode in {"sandbox", "disabled"}:
        return _check("stripe", "not_tested", "Stripe test billing is not selected. No Stripe request was made.", **extras)
    try:
        billing._stripe_configuration()
        prices = billing._price_map()
        if not prices or not os.getenv("STRIPE_WEBHOOK_SECRET", "").startswith("whsec_"):
            raise ValueError("Incomplete test setup")
    except (ValueError, TypeError):
        return _check("stripe", "not_configured", "Stripe test billing requires a test secret, webhook signing secret and at least one valid plan price. Live keys are rejected.", **extras)
    if not network:
        return _check("stripe", "configured", "Stripe test settings are present. Account access, configured prices and webhook delivery have not been verified.", **extras)
    try:
        account = billing._stripe_request("GET", "/v1/account")
        if account.get("object") != "account" or not re.fullmatch(r"acct_[A-Za-z0-9]+", str(account.get("id", ""))):
            raise ValueError("Unexpected account")
        for price_id in prices:
            price = billing._stripe_request("GET", "/v1/prices/" + price_id)
            billing._verify_price(price, price_id)
        return _check("stripe", "passed", "Stripe test account and configured monthly test prices were read successfully. No Checkout, payment or webhook delivery was tested.",
                      "stripe_test_account_and_price_read", verified_price_count=len(prices), **extras)
    except Exception:
        return _check("stripe", "failed", "Stripe test account or price read failed. No payment or Checkout was created.", "stripe_test_account_and_price_read", **extras)


def _storage_check(network):
    driver = os.getenv("STORAGE_DRIVER", "local")
    presence = {"bucket_present": bool(os.getenv("S3_BUCKET")), "endpoint_present": bool(os.getenv("S3_ENDPOINT_URL")),
                "access_key_present": bool(os.getenv("AWS_ACCESS_KEY_ID")),
                "secret_key_present": bool(os.getenv("AWS_SECRET_ACCESS_KEY")),
                "session_token_present": bool(os.getenv("AWS_SESSION_TOKEN")),
                "role_present": bool(os.getenv("AWS_ROLE_ARN")), "profile_present": bool(os.getenv("AWS_PROFILE"))}
    extras = {"driver": driver if driver in {"local", "s3"} else "invalid", "configuration": presence,
              "archive_write_verified": False, "restore_verified": False}
    if driver == "local":
        return _check("storage", "not_tested", "Local storage is selected. S3 access is optional and has not been tested.", **extras)
    try:
        if driver != "s3":
            raise ValueError("Unknown driver")
        bucket = asset_store.bucket()
        if not re.fullmatch(r"[a-z0-9][a-z0-9.-]{1,61}[a-z0-9]", bucket):
            raise ValueError("Invalid bucket")
        endpoint = os.getenv("S3_ENDPOINT_URL", "")
        if endpoint:
            parsed = urlsplit(endpoint)
            if (not parsed.hostname or not _hostname_valid(parsed.hostname)
                    or parsed.username is not None or parsed.password is not None or parsed.query or parsed.fragment
                    or parsed.path not in {"", "/"} or re.search(r"[\s\x00-\x1f\x7f]", endpoint)
                    or (parsed.port is not None and not 1 <= parsed.port <= 65535)
                    or (parsed.scheme != "https" and not (parsed.scheme == "http" and parsed.hostname in {"localhost", "127.0.0.1", "minio"}))):
                raise ValueError("Invalid endpoint")
        if bool(os.getenv("AWS_ACCESS_KEY_ID")) != bool(os.getenv("AWS_SECRET_ACCESS_KEY")):
            raise ValueError("Partial key pair")
    except (ValueError, TypeError):
        return _check("storage", "not_configured", "S3 bucket, endpoint or credential-pair configuration is incomplete or invalid.", **extras)
    if not network:
        return _check("storage", "configured", "S3 settings are present; credentials may come from the SDK chain. Bucket access and archive writes have not been verified.", **extras)
    try:
        result = asset_store.client().head_bucket(Bucket=bucket)
        if result.get("ResponseMetadata", {}).get("HTTPStatusCode") != 200:
            raise ValueError("HeadBucket did not return 200")
        return _check("storage", "passed", "S3 HeadBucket succeeded. This proves bucket access only; object upload, encryption, download and restore remain untested.", "s3_head_bucket_read", **extras)
    except Exception:
        return _check("storage", "failed", "S3 HeadBucket could not verify bucket access. No object was created, changed or deleted.", "s3_head_bucket_read", **extras)


def _oauth_check():
    token_key = os.getenv("SOCIAL_TOKEN_KEY", "")
    vault_valid = _fernet_valid(token_key)
    providers = [{"provider": name,
                  "client_id_present": bool(os.getenv(name.upper() + "_CLIENT_ID")),
                  "client_secret_present": bool(os.getenv(name.upper() + "_CLIENT_SECRET"))}
                 for name in PROVIDER_NAMES]
    configured = sum(value["client_id_present"] and value["client_secret_present"] and vault_valid for value in providers)
    return _check("oauth", "configured" if configured else "not_configured",
                  "OAuth configuration does not verify consent, token refresh, account permissions or publishing. No social API was called.",
                  configuration={"token_key_present": bool(token_key), "token_key_valid": vault_valid},
                  providers=providers, configured_provider_count=configured,
                  live_publishing_enabled=os.getenv("ENABLE_LIVE_PUBLISH", "0") == "1",
                  account_authorization_verified=False, token_refresh_verified=False, publishing_verified=False)


def _production_check(root):
    issues = validate_config(root)
    valid = not any(entry["severity"] == "error" for entry in issues)
    return _check("production_config", "configured" if valid else "not_configured",
                  "Production configuration requirements are satisfied. Deployment and provider behavior still require verification."
                  if valid else "Production configuration requirements are incomplete. Development mode remains available.",
                  issues=issues, production_config_valid=valid)


def _probe(db, root, probe, network=False):
    dispatch = {"database": lambda: _database_check(db), "state": lambda: _state_check(root),
                "renderer": _renderer_check, "workers": lambda: _worker_check(db),
                "mail": lambda: _mail_check(root, network), "stripe": lambda: _stripe_check(network),
                "storage": lambda: _storage_check(network), "oauth": _oauth_check,
                "production_config": lambda: _production_check(root)}
    return dispatch[probe]()


def _fingerprint(probe, root):
    # Compare credentials without storing their plaintext or exposing the digest.
    snapshot = {key: os.getenv(key, "") for key in FINGERPRINT_KEYS.get(probe, ())}
    snapshot["state_root"] = str(Path(root).resolve())
    return hashlib.sha256(json.dumps(snapshot, sort_keys=True).encode()).hexdigest()


def _rows(db, limit=50):
    with db() as connection:
        rows = connection.execute("SELECT id,actor,probe,result,fingerprints,checked_at FROM verification_runs ORDER BY checked_at DESC,id DESC LIMIT ?", (limit,)).fetchall()
    output = []
    for row in rows:
        try:
            result, fingerprints = json.loads(row[3]), json.loads(row[4])
            if not isinstance(result, dict) or not isinstance(fingerprints, dict):
                continue
            output.append((result, fingerprints))
        except (ValueError, TypeError):
            continue
    return output


def _aged(result):
    # JSON copying prevents cache display annotations from changing stored facts.
    copy = json.loads(json.dumps(result))
    for check in copy.get("checks", []):
        at = check.get("checked_at", 0)
        if (check.get("id") in EXTERNAL_PROBES and check.get("status") in {"passed", "failed"}
                and (_now() - at >= VERIFY_TTL_SECONDS or at > _now() + 60)):
            check["observed_status"] = check["status"]
            check["status"] = "stale"
            check["stale_reason"] = "expired"
    return copy


def history(db):
    """Newest 50 sanitized explicit runs; timestamps refer to the original probe."""
    try:
        return [_aged(result) for result, _ in _rows(db)]
    except Exception:
        raise RuntimeError("Verification history is unavailable.") from None


def _cached(check, rows, root):
    if check["status"] != "configured":
        return check
    for result, fingerprints in rows:
        for previous in result.get("checks", []):
            if previous.get("id") != check["id"]:
                continue
            if previous.get("status") not in {"passed", "failed"}:
                return check
            age = _now() - previous.get("checked_at", 0)
            changed = fingerprints.get(check["id"]) != _fingerprint(check["id"], root)
            if changed or age >= VERIFY_TTL_SECONDS or age < -60:
                check.update(status="stale", cached=True, verified_at=None,
                             checked_at=previous.get("checked_at"),
                             detail="The previous read-only probe is stale. Run the check again for current evidence.",
                             stale_reason="configuration_changed" if changed else "expired",
                             observed_status=previous["status"])
                return check
            cached = dict(previous)
            cached["cached"] = True
            return cached
    return check


def report(db, root, network=False):
    """Inspect local runtime now; probe remote providers only when requested.

No database history is written here. External evidence from an explicit run may
be reused for one hour only while its configuration fingerprint still matches.
"""
    try:
        rows = _rows(db)
    except Exception:
        rows = []
    checks = [_probe(db, root, probe, network=network) for probe in PROBES]
    if not network:
        checks = [_cached(check, rows, root) if check["id"] in EXTERNAL_PROBES else check for check in checks]
    by_id = {check["id"]: check for check in checks}
    local_ready = all(by_id[probe]["status"] == "passed" for probe in ("database", "state", "renderer", "workers"))
    required = []
    if os.getenv("MAIL_MODE", "file").lower() == "smtp":
        required.append("mail")
    if os.getenv("BILLING_MODE", "sandbox") == "stripe_test":
        required.append("stripe")
    if os.getenv("STORAGE_DRIVER", "local") == "s3":
        required.append("storage")
    production_valid = by_id["production_config"]["production_config_valid"]
    production = os.getenv("STUDIO_ENV", "development").lower() == "production"
    selected_modes_valid = (by_id["mail"].get("mode") in {"file", "smtp"}
                            and by_id["mail"]["status"] != "not_configured"
                            and by_id["stripe"].get("mode") in {"sandbox", "stripe_test", "disabled"}
                            and by_id["storage"].get("driver") in {"local", "s3"})
    ready = (local_ready and selected_modes_valid
             and all(by_id[probe]["status"] == "passed" for probe in required)
             and (production_valid or not production))
    return {"checked_at": _now(), "environment": "production" if production else "development",
            "checks": checks, "available_probes": [*PROBES, "all"],
            "local_pilot_ready": local_ready, "ready_for_pilot": ready,
            "production_config_valid": production_valid,
            "configuration_issues": by_id["production_config"]["issues"],
            "required_external_probes": required, "network_requested": bool(network),
            "verification_ttl_seconds": VERIFY_TTL_SECONDS,
            "end_to_end_verified": False, "production_release_verified": False,
            "scope_note": "Pilot readiness covers current local checks and configured providers' read-only access. It does not certify email delivery, payments, archive writes, backup restore or live publishing.",
            "last_runs": [_aged(result) for result, _ in rows[:10]]}


def run(db, root, actor, probe):
    """Explicit administrator action; run an allowlisted probe and append history."""
    if probe not in (*PROBES, "all"):
        raise ValueError("Unknown deployment probe.")
    if not isinstance(actor, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,80}", actor):
        raise ValueError("A valid administrator identifier is required.")
    chosen = PROBES if probe == "all" else (probe,)
    # Capture configuration before probing. If settings change mid-flight the
    # old fingerprint cannot later be mistaken for a verified new setup.
    fingerprints = {key: _fingerprint(key, root) for key in chosen}
    checks = [_probe(db, root, key, network=True) for key in chosen]
    result = {"id": uuid.uuid4().hex, "actor": actor, "probe": probe,
              "checked_at": _now(), "network_requested": any(key in EXTERNAL_PROBES for key in chosen),
              "checks": checks}
    try:
        with db() as connection:
            connection.execute("INSERT INTO verification_runs VALUES(?,?,?,?,?,?)",
                               (result["id"], actor, probe, json.dumps(result, separators=(",", ":")),
                                # Internal ordering uses nanoseconds so two admin
                                # runs in one second cannot resurrect an older pass.
                                json.dumps(fingerprints, separators=(",", ":")), time.time_ns()))
    except Exception:
        raise RuntimeError("The probe finished, but its result could not be recorded; check database availability.") from None
    return result
