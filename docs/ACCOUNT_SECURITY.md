# Account security and account email

This release adds email ownership verification, password recovery, password changes, a persistent authentication limiter and an encrypted mail outbox. Existing four-column `users` and three-column `sessions` tables are unchanged. The new tables are additive and work through the project's SQLite/PostgreSQL database adapter.

## Account flow

New and migrated accounts start with `email_verified=false`. Verification messages link to `/account/verify?token=...`. A user must submit the verification form to consume the link; the gateway must never verify on GET. This keeps link previews and email security scanners from completing verification. Verification tokens last 24 hours. Requesting another link invalidates the previous link and cancels its queued email when possible.

Password recovery accepts an email address and always returns the same public success response, including for unknown addresses, invalid input, throttled requests and unavailable account-mail configuration. Recovery does not modify or lock the account. Reset tokens expire after 30 minutes, and the latest request invalidates earlier reset links. A small minimum response duration reduces the fast negative-path timing difference; network and database timings are not guaranteed constant-time.

Resetting a password consumes the reset token, rotates the password salt and hash, revokes **all** existing sessions and all outstanding account tokens, and records the password-change time. The reset link proves control of the account's current email address, so recovery also marks that address verified. The user then signs in again. A password change requires the current password, changes the salt/hash and revokes all sessions and account tokens. A password change by itself does not verify the email address.

Sign-in hashes the supplied password outside the database write lock, then rechecks the same email, salt and hash while atomically inserting the session. A concurrent password rotation cannot leave an earlier validated password able to create a new session after revocation. The registration HTTP flow uses the same session issuer. The retained `login()` and `session()` helpers support trusted internal callers and tests; public sign-in must use `authenticate_session()`.

Passwords must contain 12–128 characters. The scrypt format remains compatible with existing accounts (`n=16384`, `r=8`, `p=1`, a fresh 16-byte salt). Non-ASCII passwords are supported. Tokens contain 32 random bytes; only SHA-256 digests are stored in the token table. The full links exist only inside encrypted outbox payloads and delivered email.

All account mutation routes must preserve the gateway's Origin check. Production account links are built from the configured HTTPS `PUBLIC_ORIGIN`, never from an inbound Host header. Tokens must not appear in API responses or request logs. Account pages must retain the application's no-referrer policy.

`REQUIRE_EMAIL_VERIFICATION=0` is the default development setting. Set `REQUIRE_EMAIL_VERIFICATION=1` for the production policy enforced by the gateway. Team invitation acceptance independently requires an actually verified email address; disabling the development login gate does not establish email ownership.

Protected account mutations use `account_security.session_db(db, uid, session_hash)`. This factory rechecks a live session under the same transaction lock as password rotation and sign-out, without requiring membership in the currently selected workspace. It therefore protects workspace creation, invitation acceptance and account settings even when a member has been removed from their selected workspace. A commit or rollback requires a fresh authorization check before later use of that connection. Public verification/recovery routes use their own single-use token authorization instead.

## Shared rate limits

`account_security.rate_limit(db, key, limit, window)` uses a persistent database bucket, serialized with the control-plane write lock. Multiple gateway processes share the same counters. Bucket identifiers are hashed, expired entries are removed, and at most 10,000 active buckets are retained. New keys fail closed when the bound is reached; active entries are never evicted to make room for an attacker. Each email verification or password recovery identity may request three links per hour, in addition to gateway IP/request limits.

## Development account email

The default `MAIL_MODE=file` queues real account messages and delivers them to the private filesystem without contacting a mail provider:

```text
STATE/mail-secret.key
STATE/mail-outbox/<message-id>.json
```

The development key and delivered files have mode `0600`; the mail directory has mode `0700`. A complete temporary key is linked into place atomically, so simultaneous workers never observe an empty key. An existing key with unsafe permissions or a symlink is rejected. Treat the delivered files as account secrets. They contain usable links and must not be served by the web gateway, checked into source control, or included in support downloads.

File mode supports local testing only. An operator may read the JSON file's `text` field to open the verification or reset link. Private file mail is not an external email service and does not reach a user's inbox.

## SMTP configuration

Canonical environment variables:

| Setting | Meaning |
| --- | --- |
| `MAIL_MODE=smtp` | Enables SMTP delivery by the account-mail worker. |
| `SMTP_HOST` | SMTP hostname or IP address. |
| `SMTP_PORT` | Defaults to `587` for STARTTLS or `465` for implicit TLS. |
| `SMTP_SECURITY=starttls` | Required upgrade before authentication; `ssl` enables implicit TLS. Plaintext mode is unsupported. |
| `SMTP_USERNAME` / `SMTP_PASSWORD` | Set together when the relay requires authentication. |
| `MAIL_FROM` | Bare sender email address. |
| `STUDIO_SECRET_KEY` | Valid Fernet key used to encrypt queued message bodies. |
| `PUBLIC_ORIGIN` | Trusted HTTPS application origin for production links. |
| `STUDIO_ENV=production` | Requires SMTP delivery and an explicit encryption key. |

`SMTP_TLS` and `SMTP_FROM` are accepted aliases for `SMTP_SECURITY` and `MAIL_FROM`. Canonical variables take precedence. Generate a Fernet key locally using `Fernet.generate_key()` from the installed `cryptography` package and provide it through the deployment's secret-management mechanism. The same key must be present in every process using the shared outbox. Do not rotate or delete it while encrypted mail remains queued; old payloads cannot be decrypted with a replacement key.

Both TLS modes use Python's default certificate and hostname validation. Failed greetings, unavailable STARTTLS, certificate errors and authentication errors stop delivery; there is no plaintext fallback. SMTP credentials are never written to the outbox payload or failure fields.

`mailer.check_configuration(root)` checks settings offline and returns fixed, sanitized errors. It creates no key and contacts no server. `mailer.probe(root)` performs connection, EHLO, TLS, configured authentication and NOOP, then quits. It never submits `MAIL FROM`, `RCPT TO` or message data. Its result contains no host, recipient, username, password or raw server exception.

## Durable delivery

Enqueue messages in the same database transaction as the corresponding account token, so one cannot commit without the other. `mailer.run_loop(db, root, stop_event)` delivers messages continuously; `mailer.start_worker(db, root)` returns a daemon thread and stop event. `mailer.run_one(db, root)` is useful for local testing and controlled workers.

A claim receives a 120-second lease and a random lease token. Expired claims can be recovered, and stale workers cannot finalize a newer worker's lease. Delivery runs outside the database transaction. Failures use bounded exponential backoff and stop after five attempts. Database failure fields contain fixed text rather than SMTP responses or account links. Private file delivery is idempotent for a message ID.

SMTP delivery is **at least once**: a remote server can accept a message before a connection fails or a worker crashes. Retried messages retain a stable Message-ID, but recipient systems may still deliver duplicates. Consuming a verification or reset token remains atomic and single-use even if an email is delivered twice. No automatic exactly-once email guarantee is claimed.

## Validation performed

The focused tests cover hashed one-use tokens, expiry and purpose separation, current-address binding, replacement-link invalidation, recovery response uniformity, salt rotation and session revocation, Unicode passwords, simultaneous token consumers, login/password-rotation races, transaction-level session authorization, persistent bounded rate limits, encrypted transactional enqueue, file permissions, concurrent key creation, worker lease recovery/fencing, retries, TLS certificate requirements, SMTP injection rejection, and a probe that never sends mail. SMTP tests use synthetic clients; no external email is sent.

Run:

```bash
python -m unittest -v test_account_security test_mailer test_login_rotation test_gateway
```

Implementation references: [OWASP Forgot Password Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/Forgot_Password_Cheat_Sheet.html), [OWASP Email Validation and Verification Cheat Sheet](https://cheatsheetseries.owasp.org/cheatsheets/Email_Validation_and_Verification_Cheat_Sheet.html), [Python smtplib](https://docs.python.org/3/library/smtplib.html), and [Python ssl](https://docs.python.org/3/library/ssl.html).
