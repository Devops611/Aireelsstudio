# Studio architecture and operating boundaries

## v2.3 narration timing

Project specifications carry `pacing_mode` and the selected `target_seconds`.
Preparation returns an advisory text/speed fit report; it does not synthesize
audio or enqueue work. The existing render child synthesizes and measures all
speech before allocating visual frames. Exact mode fills the selected target;
natural mode finishes at the measured requirements within that target, retaining
scene tails and user minimums. The maximum remains 240 seconds in every mode.

Measured narration/hold totals and per-scene timing travel through the worker
receipt, durable result, authenticated API and scene manifest. Final video/audio
inspection and queue validation precede credit capture. These are additive JSON
fields and require no SQL schema change. See [API_V23.md](API_V23.md).

## Processes and state

The gateway handles authentication, authorization, dashboard APIs, project validation, queue submission, and private artifact delivery. It does not render videos inside HTTP request threads. `LOCAL_RENDER_WORKERS=1` starts a convenience worker alongside the gateway; setting it to zero allows workers to be managed independently.

Each `render_worker.py` process claims one job at a time, starts a child process for its video engine, and renews its database lease. Multiple workers can render concurrently. API replicas and workers must use the same database and state directory.

```mermaid
flowchart TD
    Browser["Authenticated browser"] --> API["Gateway APIs"]
    API --> DB["Jobs, credits, accounts"]
    Worker["Independent render workers"] --> DB
    Worker --> Child["Per-attempt render child"]
    Child --> Files["Shared private state"]
    Worker --> Files
    API --> Files
    Worker --> Archive["Optional S3 archive"]
    API --> Archive
```

SQLite is the default single-host database. Its short write transactions serialize queue/accounting changes. The PostgreSQL adapter translates static parameterized SQL and uses a transaction-scoped advisory lock for those control operations. It intentionally serializes short claims and accounting decisions; rendering occurs outside that lock. This is not a benchmarked high-throughput scheduling system or a Redis-backed queue.

Connections close at context exit. Queue, ledger, subscription, and account records reside in the same database so their relevant state changes can commit together. Project specifications are JSON in the queue; asset paths are derived from validated account/project IDs.

## Render lifecycle and credits

| Transition | Credit and file behavior |
| --- | --- |
| Request → queued | Validate the specification, enforce plan quota, reserve the server quote, and insert the job in one write transaction. |
| Queued → rendering | Claim a unique lease token, record attempt count, and create a private attempt directory. |
| Rendering → ready | Verify the current lease, promote required output files, capture its reservation once, and mark the job ready. |
| Rendering → failed | A current worker records failure and releases the reservation. The user may explicitly retry. |
| Active → cancelled | Cancel the database job, clear its lease, and release its reservation. The worker stops its child after detecting lease loss. |
| Expired lease → queued | Requeue while preserving the reservation; another worker starts a new attempt. Exhausted attempts fail and release the hold. |
| Failed/cancelled → queued | Explicit retry uses the existing v1.9 job ID but a fresh reservation and lease sequence. |

The default lease lasts 60 seconds; workers renew at intervals of at most five seconds. Completion/failure/heartbeat operations check both the lease token and its expiry. Therefore an old worker cannot settle a newer attempt's reservation. A graceful worker shutdown stops its child and leaves unfinished work recoverable after lease expiry.

Database status gates downloads. Filesystem promotion and a database transaction are not one atomic storage operation: a crash can leave promoted files before a commit. Such files remain inaccessible while the durable job is not ready; an accepted recovery attempt replaces them. Attempt logs and retained deliverables stay private. Final intermediate-scene cleanup does not constitute a full retention system.

An `Idempotency-Key` is scoped to an account. Repeating a matching individual project request returns its existing job; reusing that key for a different specification is rejected. Batches validate and reserve all entries transactionally. The dashboard sends keys for its quick-render requests. Other callers should supply their own keys when retrying uncertain submissions.

## Files and object storage

`STUDIO_STATE` contains the SQLite database when selected, account style presets, per-project outputs, and attempt directories. Canonical completed artifacts are `video.mp4`, `captions.srt`, `scene-manifest.json`, and `project.json`. Account-scoped gateway routes expose an allowlist of artifacts; arbitrary files and worker logs are not public downloads.

S3 synchronization runs after render completion. Immutable keys include account, project, SHA-256, and artifact name. The archive records checksums, sizes, and synchronization status; it checks returned metadata and size after upload. Local originals are retained. A failed archive leaves the render ready and charged; `asset_store.py ACCOUNT_ID PROJECT_ID` retries synchronization without rendering again.

An authenticated download may use a 60-second presigned URL when an archived artifact needs remote delivery. That URL is a temporary bearer link. It is issued only after the gateway checks ownership and readiness. S3 does not supply shared scratch space, style files, or the local source expected by publishing.

The local and PostgreSQL Compose profiles share a named volume on one host. For cross-host replication, mount a common read/write filesystem at the same path on all relevant services. Merely selecting S3 or PostgreSQL does not make private local files available to another machine.

## Billing and external operations

The credit ledger records grants, holds, captures, and releases; available credits equal balance minus held credits. Plan job limits constrain queued plus rendering jobs, not the number of worker processes. These limits are not measured CPU, memory, GPU, or disk quotas.

Stripe mode is test-only. Account ownership and Price IDs originate on the server. Webhooks verify raw-body signatures, timestamps, event/invoice duplication, and subscription ownership; paid invoice processing supplies period grants. Provider calls happen outside the short queue/accounting lock. Details and unsupported commerce workflows are in [BILLING.md](BILLING.md).

S3, AI providers, optional voices, and social APIs remain separate external services. Real provider charges are not reconciled into this render ledger. Social publishing uses its own persistent job table and uncertainty-review states. A render success does not authorize publication. Existing agent flows require explicit render approval and create publishing drafts for later submission.

## Operations and security scope

`/healthz` reports process availability; `/readyz` verifies database access. Neither proves that a render worker is healthy, an object store is writable, or a provider token works. The dashboard exposes safe worker availability; the administrator endpoint requires `ADMIN_USER_IDS` and contains additional operational information.

Authentication uses salted scrypt password hashes, expiring opaque cookie sessions, and exact-origin checks for browser POST requests. Stripe's webhook uses its signature verification instead of browser-origin authentication. Authentication limits are bounded and persisted across replicas. v2.0 adds expiring one-use email ownership and recovery links, encrypted mail, atomic password/session rotation and server-enforced team permissions. These features have automated tests; no independent security audit is claimed.

Render children run with the service account's privileges; they are process-separated, not OS-sandboxed tenants. Operators must supply stronger isolation, bounded resources, private storage, HTTPS/proxy controls, monitoring, dependency maintenance, and tested backups before broader exposure. This package is a private pilot foundation, not a deployed production platform.


## v2.0 account and workspace identity

The session authenticates an actor user ID. `workspace_sessions` selects a workspace for that hashed session, and `workspace_members` gives the actor a role. Personal workspace IDs equal their existing user IDs; teams use separate IDs. Existing content modules receive the workspace ID as their ownership key, preserving their tenant filters and file layout. Server-administrator privileges always use the actor, never the workspace owner.

Every workspace mutation receives a scoped database factory. That connection acquires the application write transaction and rechecks session validity, selected workspace and required permission before any mutation. Role removal, password reset and sign-out use the same lock. Owner billing mappings are immutable. Queue jobs retain workspace identity while reservation and aggregate quota checks resolve the billing owner.

Account mutations that must work after team removal use a session-scoped factory without a workspace requirement. Login performs expensive hashing before the write lock, then rechecks the credential snapshot and inserts the new session atomically; password rotation cannot be bypassed by a previously validated in-flight login.

The browser binds scoped API requests to the initially opened workspace using `X-Workspace-ID`; stale tabs fail with a reload message. Team mutations require that header. Legacy personal API callers can omit it. Media URLs use the authenticated session's current workspace and an artifact allowlist.

Mail tokens and outbox messages are inserted together. Mail workers use short leased claims, network delivery outside database transactions, bounded retries and stale-worker fencing. SMTP is at-least-once; link consumption is single-use. File mode is private local delivery. Account and workspace details are in `ACCOUNT_SECURITY.md` and `WORKSPACES.md`.

Diagnostics separate configuration from scoped observations. Provider probe history is redacted and expires when old or inconsistent with current configuration. Production guards reject missing required settings before opening HTTP or starting workers. They do not provision infrastructure or attest to complete provider workflows.
