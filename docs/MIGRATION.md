# Moving SQLite accounts to PostgreSQL

The v2.1 migration helper copies a known AI Reels Studio **v1.8, v1.9, v2.0 or v2.1 account database** into a **dedicated, empty PostgreSQL database**. It preserves account IDs, password hashes, session records, encrypted social credentials, account verification/recovery state, encrypted mail, team membership, workspace selection, publishing history, brands, campaigns, queue state, and credit accounting. All 36 current tables are recognized, including destination generations, approved publishing options, encrypted delivery checkpoints and idempotency requests.

This is a database migration. Rendered videos, caption files, reference presets and other project files remain in the state volume and must be moved separately. The helper never launches a render worker, changes job statuses, posts a video, contacts a payment provider, or starts a web server.

## Before starting

1. Back up the **complete `STUDIO_STATE` directory**, including `accounts.sqlite` and any SQLite `-wal`, `-shm` or journal sidecars. Keep the original backup separately from the destination.
2. Stop **every source and destination gateway, render worker, publishing worker, and mail worker**. A migration is not a live replication or zero-downtime upgrade. Keep the old deployment stopped throughout verification and cutover.
3. Provision an empty, dedicated PostgreSQL database with a user that can create and write application tables in the `public` schema. The helper refuses unrelated tables/views, custom triggers, and any existing application records. It does not merge databases or clear a destination.
4. Install the application requirements and cloud database driver:

   ```bash
   python -m pip install -r requirements.txt -r requirements-cloud.txt
   ```

5. Set `DATABASE_URL` securely in the execution environment. It must use the `postgresql://` or `postgres://` scheme. Use TLS according to your database provider's connection requirements. Do not put the URL in a shared terminal transcript or a script committed to source control. The helper reads it from the environment and does not print its value.
6. Retain `SOCIAL_TOKEN_KEY` and `STUDIO_SECRET_KEY` (or the private development `mail-secret.key`) exactly as configured on the source. Database migration preserves the encrypted token bytes; changing that key makes the saved social credentials unreadable. Preserve the other server-side provider configuration and secrets separately.

The source file must be the account database, usually `STUDIO_STATE/accounts.sqlite`, rather than a project JSON file or a random SQLite database. Keep the source application version's files until cutover has been verified.

## 1. Inspect with the default dry-run

From the v2.1 application directory, run:

```bash
python scripts/migrate_to_postgres.py --sqlite /absolute/path/to/old-state/accounts.sqlite
```

The helper will:

- Fingerprint the original database and existing SQLite sidecars.
- Copy the stopped files into a private temporary snapshot so SQLite never needs to modify the original shared-memory sidecar.
- Open that snapshot in read-only mode, enable query-only access, and begin a consistent read transaction.
- Run integrity and foreign-key checks.
- Inventory every recognized application table and its row count.
- Connect to PostgreSQL in a read-only transaction, check the schema and verify that every existing application table is empty.
- Confirm that the original SQLite files have not changed.

A successful dry-run produces JSON with `"applied": false`, source row counts, the database SHA-256, sidecar fingerprints, and tables that would be created. **Dry-run creates no PostgreSQL tables and copies no records.** It does not inspect or upload media.

Unknown source application tables, custom source views/triggers, unsupported columns, a nonempty target, integrity errors, or a changing source cause the command to stop. Review those conditions explicitly; there is no force-overwrite option.

## 2. Apply the migration

After inspecting the dry-run output and keeping both deployments stopped:

```bash
python scripts/migrate_to_postgres.py --sqlite /absolute/path/to/old-state/accounts.sqlite --apply
```

Apply mode first creates the v2.1 target schema using the application's normal initialization, with legacy recovery disabled. It then takes the application transaction lock and locks the application tables, checks that the destination is still empty, copies the source rows with explicit column names, and verifies every destination row count before committing.

**The record copy is one transaction.** A conversion, constraint, connection or validation failure rolls back the copied records. The empty target schema may remain because schema initialization happens before the copy transaction. Original SQLite bytes remain unchanged.

Success is reported only after commit and includes:

```json
{
  "applied": true,
  "source_files_unchanged": true,
  "media_copied": false,
  "statuses_changed": false,
  "workers_started": false,
  "copied_total": 17
}
```

`copied_total` is an example; your count comes from your own source. Retain the actual JSON result with your deployment records. Errors omit connection strings, SQL parameters, credential bytes and exception tracebacks.

### If the command is interrupted

Do not assume a failed connection means the commit did not happen. A process or network interruption can occur after PostgreSQL commits and before the success message reaches the terminal.

Run the dry-run again. If the destination contains records, the helper refuses to overwrite them. Inspect the destination counts and application state before deciding whether cutover succeeded. It never automatically retries into a nonempty database or deletes ambiguous results.

## 3. Move the complete state volume

Copy the entire stopped source state directory to the destination state volume using your normal backup/restore or file-transfer process. Preserve its account-directory names and contents. All gateways, publishers and render workers must use that same shared volume when running on multiple hosts.

Configure the destination with:

- `DATABASE_URL` pointing to the migrated PostgreSQL database.
- `STUDIO_STATE` pointing to the restored/shared state directory.
- The original `SOCIAL_TOKEN_KEY`, account-mail encryption key and required provider credentials.
- The intended `PUBLIC_ORIGIN`, cookie security settings and billing/storage mode.

The old SQLite file can remain in the restored directory as a rollback artifact; with `DATABASE_URL` configured, v2.1 uses PostgreSQL. Keep that file private. S3 archiving does not replace the shared work volume in this release.

Do not run both the old and new deployments against the same restored media directory. Source and destination databases would otherwise diverge while workers write shared files.

## 4. Verify before enabling workers

Start the destination gateway with these settings first:

```bash
export LOCAL_RENDER_WORKERS=0
export PUBLISH_WORKER=0
export MAIL_WORKER=0
python gateway.py
```

Keep standalone worker services stopped as well. Check:

- An existing account can sign in with its existing password.
- Only that account's projects, styles, brands, campaigns and history are visible.
- Completed video and caption downloads work from the restored state volume.
- v1.9 credit balances, held reservations and ledger history match the source.
- Social connections are present and the original encryption key is available.
- Row counts match the retained migration report.

A v1.8 database has no v1.9 credit or queue tables. Those target tables start empty; accounts receive starter credits through the normal billing initialization when used. Existing completed projects remain filesystem-backed legacy projects. Interrupted v1.8 renders are presented for an explicit retry into the new durable queue.

Existing **v1.9 queued or leased render jobs are copied unchanged**. Starting render workers allows normal lease recovery and processing to resume. Existing publishing schedules and uncertain `uploading`/agent `dispatching` statuses are also copied unchanged. Review them before enabling a publishing worker; the migration itself performs no recovery, scheduling or remote action.

After verification, enable the worker services appropriate to your deployment. Leave the source deployment stopped, and retain its backup until the cutover has been accepted.

## Rollback considerations

Before the destination processes new work, rollback can use the original stopped SQLite deployment and its matching state backup. After the destination has accepted writes, restoring the old database loses those newer changes. This helper has no reverse migration or database merge; plan a separate reconciliation rather than restarting the old deployment on current shared files.

## Validation performed for v2.1

The actual PostgreSQL 16.2 check created all 36 tables using eight simultaneous fresh initializers and eight repeated initializers. The actual database bridge reran all 27 publishing approval/lease regressions. All passed.

| Source fixture | Source tables | Rows preserved exactly | Destination tables |
| --- | ---: | ---: | ---: |
| Populated v2.1 | 36 | 61 | 36 |
| v2.0-shaped compatibility fixture | 31 | 38 | 36 |
| v1.9-shaped compatibility fixture | 20 | 18 | 36 |

The current fixture has four connection generations, four discovered targets, six approval options, six delivery rows and three idempotency requests. Comparisons include encrypted bytes, source hashes, statuses and fractional lease values. All four migrated checkpoints completed with controlled provider responses; none contacted live services. The older-schema cases are explicitly schema-shaped fixtures, not runs of the old release binaries or customer data. Dry runs left no tables, source files were unchanged and nonempty destinations rejected repeat application.

Run `python scripts/check_postgres_v21.py --output ./postgres-v21.json`. It needs the documented disposable PostgreSQL development prerequisites. Current evidence is `validation/postgres.json`.

## Historical validation performed for v2.0

A real local PostgreSQL 16.2 instance over loopback TCP was used with the current application and all 31 recognized tables:

- A v2.0 fixture migrated **29 populated rows**, preserving every field, including membership, invitations, selected workspace, hashed account tokens, encrypted mail, binary social token data, fractional mail timestamps, audit/readiness history and a held render credit.
- A v1.9-shaped fixture migrated **9 populated rows** exactly. The original user ID resolved to its personal workspace, while credits, selected-session behavior and queued renders remained consistent. This is a synthetic compatibility fixture, not customer data.
- Dry-runs created no destination tables. Both apply paths verified copied rows and rejected a repeat apply into the populated destination.
- Original database and existing SQLite sidecar fingerprints remained unchanged.
- Eight concurrent fresh schema initializers and eight repeated initializers succeeded on PostgreSQL.

Run `python scripts/check_postgres_v2.py --output ./postgres-check` with the documented development prerequisites. Evidence is included in `validation/previous-v2.0/postgresql-v2-validation.json`. The v1.9 release also tested earlier v1.8 subset compatibility and insertion rollback; those historical tests are not represented as fresh v2.0 runs.

These are local migration tests. Hosted PostgreSQL TLS, external backup restoration and real customer data still require deployment-specific verification.
