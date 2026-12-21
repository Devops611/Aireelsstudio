# Upgrade an existing studio to v2.0

This cumulative release preserves the user IDs, password-hash format, opaque session format, media paths and v1.9 queue/accounting model. Team workspaces, account verification, encrypted mail and diagnostic history are additive tables. There is no destructive automatic migration.

## Same database backend

1. Schedule a maintenance window and stop every gateway, render worker, publisher and mail worker. Allow renders to finish or record their state before stopping. Do not point old and new workers at one shared state directory at the same time.
2. Back up the complete state directory and database using a consistent stopped snapshot. With SQLite, include any `-wal`, `-shm` and journal sidecars. With PostgreSQL, use your normal database backup, plus the shared media/style volume. Retain encryption secrets separately and securely.
3. Install v2.0 dependencies and keep the existing `STUDIO_STATE`, database connection and `SOCIAL_TOKEN_KEY` configuration. Account mail uses a separate `STUDIO_SECRET_KEY` or development `mail-secret.key`; preserve that key after first initialization.
4. Start v2.0 initially with `LOCAL_RENDER_WORKERS=0`, `PUBLISH_WORKER=0` and `MAIL_WORKER=0`. Schema initialization adds missing tables without recreating existing records.
5. Sign in with an existing account. Its personal workspace ID remains the old user ID, so existing project/style files stay in place. Existing accounts start unverified. Confirm projects, media, drafts, campaigns and credit balances against your backup.
6. Configure mail delivery. In local development, enable the file-mail worker and retrieve verification links from the private mailbox. For actual users, configure SMTP/TLS and the shared key before requiring verified access.
7. Enable `REQUIRE_EMAIL_VERIFICATION=1` when the account recovery/verification path is available. Verify an operator account and set its ID in `ADMIN_USER_IDS` for diagnostics. Production startup requires the full configuration in `DEPLOYMENT.md`.
8. Start render/mail workers, verify one complete render and its accounting, then explicitly enable any intended publishing worker. Keep live publishing disabled until its credentials, target account and approval flow have been tested.

New teams use a fresh workspace directory and their owner's existing credit pool. Existing records are not automatically transferred into a team, and the release does not implement ownership transfer. Keep old work in the personal workspace or create new team projects.

## SQLite to PostgreSQL

Use `scripts/migrate_to_postgres.py` as documented in `MIGRATION.md`. v2.0 recognizes the v1.8/v1.9 subset and all 31 v2.0 application tables. It preserves account tokens, encrypted mail payloads, workspaces, memberships, invitations, session selection, credit mappings, activity history and diagnostic history when those source tables exist.

Keep all processes stopped. The destination must be dedicated and empty. Dry-run creates no schema; apply initializes the target and copies rows transactionally with explicit columns and verified counts. Media files and keys are not copied by the database tool.

The mail timestamp columns use double precision so PostgreSQL preserves SQLite floating-point lease/delivery timestamps. Never treat a successful schema creation alone as proof that migration copied every row.

## Rollback and recovery

Retain the stopped pre-upgrade database, media snapshot, old application and secrets as one rollback set. Restoring only a database can leave media, queued work and credits inconsistent. Do not run old v1.9 code against a database after allowing v2.0 team activity: old code does not understand workspace membership or owner credit mappings. A rollback after new activity requires an explicit recovery plan and reconciliation.

This release validates migration row preservation. It does not prove your deployment's backups can restore an entire service. Rehearse restore in an isolated deployment before relying on the backup for production recovery.
