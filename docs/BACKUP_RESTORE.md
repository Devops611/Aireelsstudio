# Encrypted backup and restore rehearsal

The v2.1 backup tools capture a **stopped SQLite deployment**: the account database and SQLite sidecars, project files, reference styles, private mailbox, local encryption keys, and any other regular files under `STUDIO_STATE`. An optional private JSON map includes externally configured secrets inside the same encrypted bundle.

The tools do not start application processes, contact a provider, upload files, rotate credentials, or publish a queued post. The operator must stop **every gateway, render worker, publishing worker and mail worker** first. `--confirm-stopped` records that acknowledgment; it cannot discover or shut down other machines for you. File identity and SHA-256 checks detect changes during capture, but they do not make a running multi-process deployment a consistent filesystem snapshot.

## Scope and limits

| Property | Implemented behavior |
| --- | --- |
| Database backend | Automatic capture/restore supports SQLite. PostgreSQL uses the separate operator procedure below. |
| Encryption | Fernet-authenticated encryption of the complete archive, including filenames, manifest and optional secrets. |
| Key source | `BACKUP_KEY` or a private `--key-file`. No implicit key generation, password guessing or key printing. |
| Size limit | 256 MiB of state and optional secrets by default; `--max-bytes` can raise it only to 512 MiB. |
| File count | At most 10,000 files/directories by default; this can be lowered. |
| Memory | Encryption buffers the archive. Budget several times the selected cap in process memory. Large deployments need streaming/storage-native backup tooling. |
| Filesystem safety | Rejects symlinks, hard-linked regular files, devices/FIFOs, traversal, case-colliding paths, unlisted archive entries and compressed entries. |
| Integrity | Every regular file has size and SHA-256 metadata; a private SQLite clone passes integrity and foreign-key checks. |
| Source preservation | Original state is read only. SQLite recovery/checking runs on a private clone, preserving original WAL/SHM bytes. |
| Destination | New or empty directory only; restored files are staged, synced and installed by a directory rename on the same filesystem. No merge or overwrite of a populated destination. |
| Permissions | New encrypted archives use `0600`; restored directories use `0700` and files use `0600`. |

The command returns a JSON receipt containing counts, checksums and validation results. It never returns the key, account records, private message bodies or secret values. The encryption key and any separate deployment configuration must be preserved outside the backup state and separately from the archive storage.

## 1. Generate and preserve a backup key

The backup key is separate from `STUDIO_SECRET_KEY`, `SOCIAL_TOKEN_KEY` and v2.4's `MODEL_CONNECTION_KEY`. Create it once in a private directory outside `STUDIO_STATE`. The example writes the key without printing it:

```bash
mkdir -m 700 private-keys
mkdir -m 700 private-backups
python - <<'PY'
import os
from cryptography.fernet import Fernet
fd = os.open('private-keys/backup.key', os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
with os.fdopen(fd, 'wb') as f:
    f.write(Fernet.generate_key() + b'\n')
PY
```

Protect a second copy in your normal secret manager or offline key storage. A lost key makes the archive unrecoverable. Do not store that key inside the state being archived, embed it in a command-line argument, or include it alongside an archive sent to another person.

## 2. Capture a stopped SQLite deployment

Keep the application stopped throughout capture. Use a fresh archive filename:

```bash
python scripts/backup_studio.py \
  --state /absolute/path/to/state \
  --output private-backups/studio-2026-12-14.rsbackup \
  --key-file private-keys/backup.key \
  --confirm-stopped
```

The tool preserves SQLite `-wal`, `-shm` and journal files when present. It validates a copied database with those sidecars; it does not checkpoint or write the original database. A changing source or invalid SQLite database stops the command without publishing an archive. Existing output paths are refused.

Keep the restored SQLite database and all restored sidecars together. Committed transactions may still exist in `accounts.sqlite-wal`; copying only `accounts.sqlite` out of a restored tree can discard them. Validation opens a separate temporary clone with the matching sidecars, while the archived and restored source bytes remain intact. The WAL test specifically verifies recovery of a committed row that depends on the WAL file.

Copy the encrypted archive to your established backup destination after reviewing the success receipt. That transfer is a separate operator action; the tool creates a local backup only.

### Optional deployment secrets

Application secrets provided through environment variables are not automatically visible in the state directory. You can supply a private JSON file:

```json
{
  "STUDIO_SECRET_KEY": "YOUR_EXISTING_APPLICATION_KEY",
  "SOCIAL_TOKEN_KEY": "YOUR_EXISTING_SOCIAL_KEY",
  "MODEL_CONNECTION_KEY": "YOUR_EXISTING_MODEL_CONNECTION_KEY",
  "PUBLIC_ORIGIN": "https://studio.example.com"
}
```

Use actual existing values in a file owned by the backup operator with `0600` permissions. Do not put the backup encryption key in this map. Add `--secrets /private/path/deployment-secrets.json` when creating the backup. There is no environment dump, and the data is never executed or sourced as shell code.

Include any externally supplied OAuth client secrets and provider configuration needed by your deployment, or preserve them separately in its secret manager. Saved OAuth tokens in the account database require the original `SOCIAL_TOKEN_KEY`; new provider credentials or a new token key do not decrypt the old records. Restoring these settings does not enable the live publishing gate or approve pending posts by itself.

For v2.4, saved model API keys and bridge payloads require the original `MODEL_CONNECTION_KEY`. If development generated `STUDIO_STATE/model-connections.key`, that regular private file is included with state. An environment-managed key must be included explicitly or retained in your secret manager. Stop outbound GPU bridge workers during the rehearsal too, and revoke or rotate their tokens before attaching a restored deployment. Preserve uncertain/expired inference status; restoring state is not permission to repeat remote inference automatically.

After restore, this optional map appears at `_restored_configuration/secrets.json` under the restored state. Review and restore those settings through your normal secret-management process; the tool does not activate them. An existing `_restored_configuration` tree is preserved by ordinary backups, but cannot be combined with another `--secrets` map because that would create an ambiguous destination.

## 3. Verify without restoring state

```bash
python scripts/restore_studio.py \
  --archive private-backups/studio-2026-12-14.rsbackup \
  --key-file private-keys/backup.key \
  --verify-only
```

This authenticates/decrypts the backup, validates every file and SQLite in private temporary scratch, and returns a receipt. It does not modify application state or start services. A verification pass establishes archive readability and database integrity, not that every provider credential remains valid or every hosted dependency can be recovered.

## 4. Restore to an isolated directory

Stop the application that will use the destination. Choose a new directory, or one that is empty:

```bash
python scripts/restore_studio.py \
  --archive private-backups/studio-2026-12-14.rsbackup \
  --destination /absolute/path/to/rehearsal-state \
  --key-file private-keys/backup.key \
  --confirm-stopped
```

A wrong key, tampered archive, invalid manifest, unsafe path, corrupted database or populated destination fails without merging files into an existing state. If a process is interrupted after the final rename but before its success receipt, verify the destination explicitly; do not assume the command did nothing or rerun into a populated directory.

Start a rehearsal with workers and live provider actions disabled. Use a separate loopback port and the matching origin. Keep the original service stopped if it would share this state or external side effects:

```bash
export STUDIO_STATE=/absolute/path/to/rehearsal-state
export PUBLIC_ORIGIN=http://127.0.0.1:8010
export BIND=127.0.0.1
export PORT=8010
export STUDIO_ENV=development
export SECURE_COOKIE=0
export TRUSTED_PROXY_CIDRS=
export REQUIRE_EMAIL_VERIFICATION=0
export MAIL_MODE=file
export MAIL_WORKER=0
export LOCAL_RENDER_WORKERS=0
export PUBLISH_WORKER=0
export ENABLE_LIVE_PUBLISH=0
export DATABASE_URL=
python gateway.py
```

Reapply the original application encryption keys privately before inspecting encrypted provider/mail records. Confirm sign-in, personal/team selection, media downloads and credit balances against the saved receipt and source. When ready, explicitly start a renderer and run a test video. Recovery does not authorize previously queued emails or social posts; review pending work before enabling delivery/publishing workers.

The backup retains existing sessions and their expirations. It does not make a security-incident decision for the operator or silently revoke all users. If restoring after a credential compromise, rotate/revoke affected credentials and sessions through a separately reviewed incident recovery procedure.

## PostgreSQL deployments

The automatic tool **refuses capture when `DATABASE_URL` selects PostgreSQL**. A leftover `accounts.sqlite` file beside a PostgreSQL deployment is not a backup of its active database. The SQLite helper must not be used as a substitute for a PostgreSQL export.

For a PostgreSQL hosted pilot, use this stopped operator workflow:

1. Stop all application processes, including every host's workers and publishers. Keep other writers to the dedicated database stopped while pairing its database snapshot with media/state.
2. Use the database provider's backup/snapshot service or a supported `pg_dump` client. Preserve the complete shared state volume, application keys and service configuration from the same maintenance window. Encrypt and checksum the database/state/configuration artifacts using the deployment's established backup tooling.
3. Keep PostgreSQL credentials out of command-line arguments and logs. A private libpq service/password file can supply the connection. With that service configured, a custom-format dump can be created with:

   ```bash
   PGSERVICE=studio-backup pg_dump --format=custom --no-owner --no-acl --file=/private/backup/reels.dump
   ```

4. Restore into a **dedicated, empty** recovery database created for the rehearsal, using the appropriate trusted TLS configuration. A custom-format dump uses `pg_restore`, for example:

   ```bash
   pg_restore --exit-on-error --single-transaction --no-owner --no-acl \
     --dbname=service=studio-recovery /private/backup/reels.dump
   ```

5. Restore the paired state volume into a new isolated location, restore the original keys, point the rehearsal at the new database, and validate counts, ownership, credits and media before starting any external-action worker. Review database grants separately because the example omits old ownership/ACLs.

This release does not implement an automated PostgreSQL backup bundle, remote snapshot management, or database restore command. PostgreSQL-to-state recovery remains an operator-managed procedure. The SQLite rehearsal tests and the application's separate PostgreSQL migration tests must not be represented as proof of that hosted restore procedure.

## Executed tests and references

`python -m unittest -v test_backup_restore` exercises actual encryption, CLI backup/verify/restore, source-byte preservation, SQLite WAL rows, accounts/credits/media/key recovery, optional secret maps, mode checks, changed inputs/destinations, wrong keys, tampering, corrupt manifests, symlinks/hardlinks/special files, size bounds and compressed-archive rejection. All data is synthetic and temporary; no backup is uploaded or emailed.

A separate full-application rehearsal captured and restored a 36-table SQLite state, original encryption settings and a real MP4. The restored gateway was started on loopback with all workers disabled. HTTP checks verified the original password login, verified email state, personal/team selection, member role, credit balance and reservation, queued job visibility, cancellation/refund and a byte-range download of the original MP4. The source hashes remained unchanged. The release validation receipt records this local rehearsal; it does not claim a hosted PostgreSQL or TLS deployment.

Primary references consulted 14 December 2026:

- [SQLite: corruption risks when copying database/journal files](https://www.sqlite.org/howtocorrupt.html)
- [SQLite: online backup API](https://www.sqlite.org/backup.html)
- [PostgreSQL 16: SQL dumps and consistency](https://www.postgresql.org/docs/16/backup-dump.html)
- [PostgreSQL 16: pg_restore](https://www.postgresql.org/docs/16/app-pgrestore.html)

The implemented format and limits above describe this release's own code. It intentionally uses stopped filesystem capture, with source verification and private database validation, instead of claiming online cross-file consistency.
