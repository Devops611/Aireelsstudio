# Deployment diagnostics and production configuration

AI Reels Studio v2.1 retains the scoped diagnostic checks introduced in v2.0. Settings being present, a successful service connection, and an end-to-end product operation are separate facts. The deployment dashboard keeps those distinctions visible. The new Caddy/managed-PostgreSQL reference profile is documented in [HOSTED_PILOT.md](HOSTED_PILOT.md); encrypted stopped-state SQLite recovery is in [BACKUP_RESTORE.md](BACKUP_RESTORE.md).

The default configuration remains suitable for local development and a supervised pilot. `STUDIO_ENV=production` enables stricter configuration rejection before the gateway starts. This flag does not provision infrastructure, certify a public SaaS release, or enable live payments.

## Run the doctor

From the project directory and the same environment used by the gateway:

```bash
python scripts/doctor.py
python scripts/doctor.py --json
```

The doctor checks the configured database with `SELECT 1`, tests its own state directory with a private temporary file, invokes local render tools, and reads render worker heartbeats. A configured remote PostgreSQL database is queried even without `--network`. It does not initialize application schemas, create a missing SQLite database, start a worker, create encryption keys, or append verification history. Its temporary state probe is removed before returning.

Exit code `0` means the scoped pilot checks passed. Exit code `1` means they did not. An empty deployment can therefore return a useful JSON report with exit code `1`; initialize the application and start a worker before expecting the local pilot checks to pass.

Explicitly enable the limited provider checks with:

```bash
python scripts/doctor.py --network --json
```

This opt-in permits the SMTP, Stripe test and S3 operations described below. It does not send email, create Checkout sessions, charge money, upload objects, alter provider settings, refresh social tokens, or publish social posts. The administrator dashboard can request an individual probe and store its sanitized result; the CLI prints results without adding history.

## What each check means

| Check | Successful evidence | Work still unverified by this check |
| --- | --- | --- |
| Database | A new configured connection returned `1` | Full schema, migrations, backup restore, failover, load |
| State volume | One private temporary file was written, synced, read and removed | Mount consistency across containers, capacity, completed project recovery |
| Render tools | FFmpeg and FFprobe respond; eSpeak or FFmpeg flite is available | A new 1080p encode, all codecs/effects, Bengali voice output |
| Worker heartbeats | At least one registered render worker has a current heartbeat | A completed render, every worker's dependencies or mount access |
| SMTP | TLS handshake, EHLO, configured authentication and NOOP succeed | Sender approval, inbox placement, actual verification/reset/invitation delivery |
| Stripe test | Test-key account read and configured active monthly test-price reads succeed | Checkout, webhook delivery, real charges, subscription renewal behavior |
| S3 | `HeadBucket` returns success | `PutObject`, encryption, immutable archive integrity, download, restore |
| Social connections | Selected OAuth client settings and token encryption key are present | App approval, account consent, refresh tokens, API scopes, publishing |
| Production configuration | Required production settings satisfy local validation | Deployment, certificate trust in practice, provider connectivity, capacity or release acceptance |

SMTP authentication is checked when `SMTP_USERNAME`/`SMTP_PASSWORD` are configured. A provider that accepts an authenticated or unauthenticated connection can still reject real messages. S3 `HeadBucket` requires bucket access and does not imply object upload permission. Stripe probes use the application's pinned API version and accept test keys only.

The six status values have specific meanings:

| Status | Meaning |
| --- | --- |
| `not_configured` | Required settings are absent or invalid |
| `configured` | Local settings are present, with no current successful provider observation |
| `passed` | The exact operation named by `scope` succeeded |
| `failed` | That operation was attempted and failed |
| `not_tested` | The optional service is not selected, or a runtime check could not yet be attempted |
| `stale` | A previous provider observation expired or relevant configuration changed |

Every check has `checked_at`, `scope`, `cached`, and `verified_at`. `verified_at` is `null` for configuration-only checks and failed probes. The history timestamps are UTC Unix seconds; presentation can format them in the viewer's timezone.

Provider observations are reused for at most one hour. A fingerprint of relevant environment settings also invalidates the dashboard's cached observation after a configuration change. Secret values and those fingerprints are not included in API responses. The database stores only fixed diagnostic messages, boolean configuration presence, non-sensitive counts, timestamps, actor IDs and private fingerprints. Raw SMTP replies, provider bodies, credentials, bucket names and endpoint addresses are omitted. Historical entries preserve what happened at that time; they are not a claim of current service health.

`local_pilot_ready` requires the database, state, render tools and worker heartbeat checks. `ready_for_pilot` additionally requires current read-only probe passes for any selected SMTP, Stripe test or S3 integration and, in production mode, valid production configuration. `production_release_verified` and `end_to_end_verified` remain false because these diagnostics do not execute a complete release acceptance run.

## Production configuration gate

Set production settings in the server's environment or secret manager. Keep secrets out of client-side JavaScript, HTML and source control.

```dotenv
STUDIO_ENV=production
PUBLIC_ORIGIN=https://studio.example.com
SECURE_COOKIE=1
REQUIRE_EMAIL_VERIFICATION=1

MAIL_MODE=smtp
SMTP_HOST=smtp.example.com
SMTP_PORT=587
SMTP_SECURITY=starttls
SMTP_USERNAME=replace-in-secret-manager
SMTP_PASSWORD=replace-in-secret-manager
MAIL_FROM=noreply@example.com
STUDIO_SECRET_KEY=replace-with-one-generated-fernet-key

DATABASE_URL=postgresql://studio:replace-in-secret-manager@db.example.com/studio?sslmode=verify-full
BILLING_MODE=disabled
STORAGE_DRIVER=local
ENABLE_LIVE_PUBLISH=0
```

The placeholder values above are deliberately unusable. Supply real deployment settings privately. Generate the mail encryption key once, retain it in the secret manager, and use the same value in the gateway and any mail worker. Losing or changing this key without a migration makes queued encrypted mail unreadable.

```bash
python -c 'from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())'
```

The startup gate rejects:

- An origin with HTTP, credentials, a path, query or fragment. Use an exact origin with no trailing slash.
- Disabled secure cookies or email verification.
- A missing or invalid Fernet key.
- File mail mode, incomplete SMTP settings, or plaintext SMTP. `SMTP_SECURITY=ssl` is also supported, usually with port `465`.
- SQLite or an invalid PostgreSQL URL. A non-loopback PostgreSQL host requires `sslmode=verify-full`; arrange the server certificate and trusted CA accordingly. Host/hostaddr/service query overrides are rejected.
- Development sandbox plan grants. Use `BILLING_MODE=disabled` or an explicitly labeled `stripe_test` setup. Live Stripe keys remain unsupported.
- An unknown storage driver or incomplete selected S3 configuration.

Loopback PostgreSQL is exempt from the remote TLS requirement. A separate Compose service named `postgres` is not loopback: the default no-TLS Compose setup must remain in development mode, or receive a PostgreSQL TLS configuration before production mode is used.

Enabling live publishing adds a diagnostic warning about its unverified state. These diagnostics do not test or approve any real account's publish permission. Current official API coverage and restrictions remain those of the actual publishing adapters.

The public process and database health endpoints are operational signals, not substitutes for this scoped report. Administrator diagnostics and explicit probe actions must stay behind the gateway's administrator allowlist and authenticated, same-origin controls.

## Release acceptance outside the doctor

Before treating a deployment as ready for real customers, complete and record the relevant end-to-end operations in its own environment: account verification and password reset delivery, role isolation with multiple accounts, a queued 1080p render and authenticated download, archive upload and restoration if S3 is enabled, Stripe **test** Checkout plus signed webhook handling if selected, and the explicitly permitted platform publishing workflow. Keep the failure and recovery results with the release record.

Build-time provider tests in `test_readiness.py` use controlled fakes. They verify request boundaries, rejection of live Stripe credentials, expiry and configuration invalidation, and redaction. Passing these tests is not evidence that a particular SMTP account, Stripe account or S3 bucket works. The build does not include real provider credentials or perform those real provider operations.

Docker image execution and rendered browser behavior need their own deployment checks; neither is established by a successful doctor report. Database and asset backups also need a separately exercised restore procedure.

## Reference documentation

The implementation's protocol choices follow these primary references:

- [Python 3.12 SMTP client, TLS and low-level commands](https://docs.python.org/3.12/library/smtplib.html)
- [AWS S3 HeadBucket access and response semantics](https://docs.aws.amazon.com/AmazonS3/latest/API/API_HeadBucket.html)
- [PostgreSQL 16 certificate and hostname verification](https://www.postgresql.org/docs/16/libpq-ssl.html)
- [Stripe account retrieval](https://docs.stripe.com/api/accounts/retrieve)
- [Stripe price retrieval](https://docs.stripe.com/api/prices/retrieve)

Reviewed for this implementation on 14 December 2026. The application pins its Stripe API version independently of the documentation site's default examples.
