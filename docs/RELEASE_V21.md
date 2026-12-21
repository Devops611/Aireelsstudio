# v2.1.0 — Verified Publishing & Deployment Pilot

Release date: **14 December 2026** (Asia/Dhaka).

## Outcome

A cumulative upgrade from v2.0 with four official API upload adapters, account destination discovery, explicit publication approval, durable delivery tracking, a new publishing/connection interface, encrypted SQLite recovery tools and a hosted deployment reference profile.

This is a **tested private-pilot build**. “Verified” describes the app's destination, media, approval and provider-response checks. It does not mean a live account post, hosted deployment or external service was verified. No real social post, external email, live charge or infrastructure deployment was made during this release.

## Added and integrated

### Account-bound publishing

- YouTube channel upload with a pre-write current-channel read, explicit Private/Unlisted/Public audience, made-for-children and synthetic-media disclosures, resumable upload protocol, processing checks and actual privacy readback.
- Facebook Page Reels with local byte streaming, publish phase and publication-status confirmation. Pages offer Public audience only.
- Instagram professional Reels using a connected Facebook Page and Facebook Login for Business. Direct upload, container processing, one-time publication and a later permalink read are separate steps.
- LinkedIn member video with validated multipart ranges, signed URLs without forwarded bearer tokens, ordered ETags, processing and Posts API acceptance. Public/Connections audience is explicit. Organization posts are not included.
- Server-side discovery supplies destination IDs. Editable requests cannot supply arbitrary author/Page IDs. Discovery expires after seven days. Reauthorization changes a connection generation and invalidates earlier destination approval.
- Supported refresh grants use a single database lease and compare-and-swap commit. Disconnect or reauthorization during refresh/OAuth cannot resurrect obsolete credentials. Expired grants without supported refresh require reconnection.
- Optional Meta Login for Business configuration IDs select an operator-defined User access token flow. Existing Instagram-only connections must reconnect.

### Approval and delivery

- Each platform has its own title, caption/description, hashtags, destination, audience and disclosures.
- Owner/Admin consent binds the source video SHA-256, source size, destination generation and normalized metadata. Editors can prepare and revise drafts; a saved draft does not authorize uploading.
- Preflight inspects the actual file and cached discovery, without contacting a provider. The upload worker verifies a private source snapshot before encoding, so a changed file cannot silently replace the approved content.
- Per-provider normalization uses inspected final media; portrait scaling/padding preserves duration and framing. Meta encoding additionally targets the required audio/video profile.
- Multi-platform creation is atomic and idempotent; delivery is independent and concurrent. One platform may succeed while another remains in review.
- Renewable leases and durable write markers prevent stale workers from continuing effects or overwriting later outcomes. Current role, destination and operator gate are rechecked before each write.
- Checkpoints are encrypted and survive worker restarts. Read-only failures have bounded backoff. An uncertain external write enters Review instead of blindly repeating an upload/post.
- Draft revisions detect concurrent edits. Manual safe retry requires fresh approval. Cancellation and calendar rescheduling affect only the allowed undispatched states.
- Processing starts its 24-hour deadline at dispatch, including jobs scheduled long after draft creation. Unsupported or legacy unapproved jobs cannot become live posts automatically.

### Recovery and deployment

- Encrypted stopped-state SQLite archives include the database and matching sidecars, local media/state/keys and an optional explicit secrets map.
- Authenticated encryption, bounded extraction, SHA-256 manifest validation, SQLite integrity checks and safe paths protect recovery. Restore uses a new/empty private directory without merging over existing state.
- Automatic backup is bounded to 256 MiB by default and at most 512 MiB; it buffers data and is a pilot tool. PostgreSQL automatic backup/restore is not supported.
- The Caddy reference profile keeps the application port internal, uses strict production startup policy and an external PostgreSQL connection with certificate-validated TLS.
- Client IP headers are trusted only from the configured exact proxy network. Caddy overwrites the selected header; untrusted/invalid values fall back to the socket peer.
- OAuth keys, API versions, queue controls and live gate are passed through server environment templates. Live publishing defaults off.

## Validation evidence

The complete regression run passed **318 tests**. A subsequent targeted run passed **15 UI/HTTP tests**, comprising one newly added JavaScript contract test and 14 repeated HTTP regressions. That is **319 distinct Python-discovered test cases** across the executed runs; PostgreSQL reruns are counted separately. Exact runs and final UI checks are recorded in `validation/release-validation.json` and the accompanying logs.

| Check | Observed scope/result |
| --- | --- |
| Automated Python tests | 318 passed in the full run; 15 passed in the targeted UI/HTTP run. Includes actual HTTP account/workspace/publishing flows, adapter protocols, transport boundaries, queue races, encrypted recovery and proxy trust. No failures or skips in these runs. |
| Publishing queue | 29 focused SQLite checks, including the final normalization decisions. The 27 approval/idempotency/destination/snapshot/draft/scheduling/lease/checkpoint/uncertainty cases also passed through the actual PostgreSQL bridge. Database reruns are not additional distinct feature tests. |
| PostgreSQL 16.2 | 36 tables, eight concurrent fresh initializers and eight repeated initializers passed. Binary checkpoints and double-precision lease timestamps were checked. |
| Current SQLite → PostgreSQL migration | All 61 populated v2.1 fixture rows preserved exactly, including every new table. Four migrated provider checkpoints completed using controlled responses. |
| Older schema fixtures | v2.0-shaped: 31 source tables/38 rows. v1.9-shaped: 20 tables/18 rows. Both migrated exactly to 36 tables. These are synthetic compatibility fixtures, not executions of the old binaries. |
| Actual video pipeline | Two workers rendered two videos concurrently through real HTTP and the durable queue. 1080×1920, 30 fps H.264/AAC; demo duration 7.942993 seconds. Five credits captured, zero left reserved. |
| Meta encoding | Four real FFmpeg checks passed, including 48 kHz stereo AAC-LC, measured audio bitrate, progressive yuv420p, padding/duration and closed-GOP IDR/keyframes every two seconds. The actual demo normalized to 192,055 bps audio and passed both Meta preflights. |
| Four-provider rehearsal | Real gateway, source MP4, FFprobe, source verification, encoding where required, database queue, adapters and streaming transport. Provider HTTP replies are simulated, and non-loopback sockets are denied. |
| Full-app SQLite restore | Original password login, verified email, team roles/selection, credits/reservation, queued job cancellation/refund and real MP4 byte-range download all worked after recovery. Original state remained unchanged. |
| Hosted configuration | Three YAML profiles, two environment templates, exact proxy trust and strict startup policy checked offline using synthetic values. No container, certificate or remote service was run. |
| Interface | Real Node VM execution against a DOM test double checked explicit choices, preflight expiry/change races, role gates, retries/new publishing intent, draft revisions, scheduling and safe links. Syntax and HTTP asset access also passed. No rendered browser screenshot or visual browser certification is claimed. |

The publishing rehearsal deliberately labels all post IDs and URLs as **simulated**. They are test evidence, not real posts. Its transport checks complete streamed byte ranges against the inspected prepared file; Meta output can differ from the source because it is normalized.

Current receipts live directly under `validation/`. Inherited v2.0 receipts are retained under `validation/previous-v2.0/` and are historical, not freshly executed v2.1 evidence.

## Meaning of platform outcomes

| Platform | What the app records | What remains unverified |
| --- | --- | --- |
| YouTube | Uploaded video/channel match, successful processing and actual privacy; Private gets a separate status. | Real account/app eligibility, actual live upload and viewer access. |
| Facebook | Provider publication phase plus a canonical URL derived from the confirmed video ID. | Real Page posting rights, app review and browser visibility. |
| Instagram | Published media ID and subsequent provider permalink. | Real professional account/Page eligibility, permissions and final feed appearance. |
| LinkedIn | Successful Posts API acceptance, returned post URN and derived review URL. | Public visibility readback, real member grant and live publication. |
| TikTok / X | OAuth connector and drafts. | Upload/post adapters, required creator consent/access-tier flows and live delivery. |

No adapter automatically resumes an uncertain byte transfer. A Review job requires inspecting the provider account; there is no operator reconciliation UI or automatic remote deletion. Scheduling is owned by the app's continuously running worker; it is not a guarantee that provider processing finishes at the exact scheduled second.

## Upgrade from v2.0

1. Stop every writer and preserve the database, complete state and original encryption keys. Test recovery in an isolated directory.
2. Install the cumulative package. Five tables are additive; existing account/project/media paths remain unchanged.
3. Keep publishing disabled during the first startup and review old queued/uploading jobs. Unapproved legacy jobs are held rather than assigned implicit approval.
4. Reconnect providers that lack the new read scopes or the required Meta login product. Discover current destinations. Existing drafts require explicit audience and disclosure review.
5. Configure supported API versions and exact callback origins privately. Enable the operator gate only for a separately authorized account pilot; each post still requires approval.
6. For hosted deployment, follow `docs/HOSTED_PILOT.md`; for PostgreSQL migration, follow `docs/MIGRATION.md`.

Retain the pre-upgrade database/state backup. After the new version accepts writes, a simple rollback to the old database would lose those writes; no reverse migration or merge tool is supplied.

## Remaining work

Live OAuth/app access and controlled account publication still need user-supplied deployment credentials and explicit post authorization. SMTP delivery, live payments, S3 upload/recovery, hosted TLS, Docker/Caddy runtime and managed PostgreSQL recovery have not been exercised here. Billing remains disabled/sandbox/Stripe test according to configuration; live commerce is not enabled.

The cumulative creator retains its documented limits: offline template planning without an AI key, experimental Bengali narration, procedural 3D rather than arbitrary 3D scenes, and a HyperFrames integration boundary rather than certified native execution. This release does not change those claims.

## Proposed next milestone

**v2.2 — Creator Publishing Expansion & Delivery Reconciliation:** implement the remaining TikTok/X upload flows against their current official requirements, add an operator review/reconciliation workspace for uncertain deliveries, and improve provider-specific delivery diagnostics. Actual account pilots remain contingent on configured apps, grants and an explicitly approved post.
