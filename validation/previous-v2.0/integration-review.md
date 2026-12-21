# AI Reels Studio v2.0 integration review

## Reviewed changes

Reviewed gateway and project integration for account/workspace confusion, role escalation, unauthorized publishing or connection management, stale session mutation, cross-workspace asset access, and owner credit allocation.

The reviewed gateway resolves the actual account separately from the selected workspace, scopes legacy ownership keys to that workspace, requires an explicit matching workspace header for team mutations, and uses a transaction-scoped database factory for protected writes. Project submission reserves the workspace owner's credits. Editors can create renders and publishing drafts; publishing approval/scheduling and social authorization require administrator/owner permissions. Billing details are redacted for other members. Public download handlers remain scoped to the selected workspace.

## Issues identified and corrected during integration

| Finding | Correction incorporated by the responsible agent |
|---|---|
| An old password login could create a new session after concurrent password rotation. | Public login now rechecks the verified credential snapshot and inserts the session inside one write transaction. |
| Workspace creation/acceptance checked the session only before entering their mutation. | Account-scoped database factories now recheck the active session in the mutation transaction. |
| The migration table allowlist contained only v1.9 tables. | It now contains all 31 v2.0 tables in dependency order. |
| Mail timestamps declared as `REAL` would lose precision in PostgreSQL's single-precision type. | Four mail scheduling/lease timestamps now use `DOUBLE PRECISION`. |
| Two schema initializers lacked the shared PostgreSQL DDL lock. | `readiness.init` and `social.init` now begin the same write transaction as other initializers. |

No additional role or workspace bypass was found in the reviewed gateway/project paths. This review is scoped to the changed integration and the test cases below.

## PostgreSQL verification

Runner: `scripts/check_postgres_v2.py`.

Executed against a real temporary PostgreSQL 16.2 instance with psycopg 3.3.10, using loopback TCP and explicitly disabling Unix sockets. The process and clients ran in the same execution environment. No provider APIs were called, and no mail was delivered.

- All 28 workspace and shared billing tests passed against the real PostgreSQL DB-API bridge.
- Eight concurrent first-start `gateway.init_all` calls succeeded against an empty database.
- Eight repeated concurrent initialization calls succeeded.
- All 31 application tables were present, and workspace session foreign keys used `ON DELETE CASCADE`.
- Mail due times and fractional epoch values round-tripped exactly. Lease expiry occurred at the precise boundary, duplicate current-lease claims were denied, and stale worker completion was fenced out.
- A v2.0 SQLite fixture with account security, encrypted mail outbox, pending and accepted invitations, selected team session, render reservation, binary social token fixture, audit event, and readiness history migrated successfully. All 29 populated rows across the 31-table schema matched field-for-field, including floating-point timestamps and binary values.
- A separate v1.9-shaped SQLite fixture migrated successfully. Its nine populated rows matched exactly, the legacy user ID resolved to the personal workspace, and the queued project remained accessible under that same ID.
- Both migration paths passed dry-run and apply, preserved source file fingerprints, rejected a repeat apply into a populated destination, and preserved balances, reservations, queue status, and session scope.

The PostgreSQL runner adapts one SQLite-specific dialect assertion to expect `postgres`; all other workspace/shared-billing test bodies are unchanged. The v1.9 case is a synthetic fixture with the earlier release's table shape, not a migration of a live customer database.

Evidence: `postgresql-v2-validation.json`, `postgres-tests.txt` in this validation directory.
