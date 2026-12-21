# v2.1 publishing and connection API

These additions use the same cookie authentication, origin checks, verified-account policy, current workspace selection and role enforcement as [API v2](API_V2.md). Supply `X-Workspace-ID` for team mutations. The browser context wrapper pins the page's original workspace, preventing another tab's selection from silently retargeting writes. IDs below are descriptive placeholders, not usable IDs.

## Routes

| Method/path | Permission | Behavior |
| --- | --- | --- |
| `GET /api/publish/providers` | Read | Capabilities, audience choices, live gate and platform-specific limitations. |
| `GET /api/social` | Read | Configured/authorized state and destination count; no tokens. |
| `POST /api/social/connect` | Connections write | Returns an official OAuth URL for `{provider}`; creates short-lived workspace/provider-bound state. |
| `POST /api/social/disconnect` | Connections write | Removes saved authorization, destinations, refresh metadata and pending OAuth states for this workspace/provider. |
| `POST /api/social/discover` | Connections write | Explicit provider reads to discover eligible destinations. Limited to eight requests per minute per actor. |
| `GET /api/social/targets` | Read | Server-created target IDs, provider, public destination identity, label and discovery freshness. |
| `POST /api/publish/preflight` | Content write | Actual video measurements, planned normalized format and cached destination checks; does not upload or call a provider. |
| `POST /api/publish` | Content write for drafts; Publish write otherwise | Atomic multi-platform job creation with explicit approval for now/schedule. Optional `Idempotency-Key`. |
| `GET /api/publish` | Read | Up to 500 workspace jobs with metadata, destination, status, safe details, revision and completed post URL. |
| `POST /api/publish/draft` | Content write | Revision-checked draft metadata/destination editing. |
| `POST /api/publish/action` | Publish write | Submit, safe retry or cancellation with state checks. Submit/retry requires fresh explicit approval. |
| `POST /api/calendar/reschedule` | Publish write | Atomically moves already-approved queued jobs. It never approves a draft. |

Owner/Admin have Publish and Connections write. Editors have Content write; Viewers have read only. All mutations recheck current membership/session in the database transaction. Approval is also checked when the worker claims a job and before each provider write, so role revocation affects already-approved work that has not performed its next write.

## Metadata and destinations

`GET /api/social/targets` returns records such as:

```json
{
  "id": "server-generated-target-id",
  "provider": "youtube",
  "external_id": "provider-channel-id",
  "label": "My channel",
  "kind": "channel",
  "verified_at": 1797220800,
  "current": true,
  "verification_scope": "provider destination read; publishing untested"
}
```

The caller supplies the server target `id` when publishing. Arbitrary Page IDs, author URNs or account IDs from a request are not accepted as destinations. A discovered target expires after seven days. Reauthorization changes the connection generation and invalidates previous destinations/approvals. Discovery preserves target identity for the same account within the same generation. A confirmed empty discovery removes stale targets.

Facebook stores Page credentials encrypted separately from the user token. Instagram discovers `instagram_business_account` from the connected Page. LinkedIn obtains the author from the current OIDC user-info subject; organizations are not supported. Tokens never appear in list/status/checkpoint responses.

Example create payload:

```json
{
  "project": "completed-project-id",
  "providers": ["youtube", "linkedin"],
  "targets": {
    "youtube": "discovered-youtube-target-id",
    "linkedin": "discovered-linkedin-target-id"
  },
  "metadata": {
    "youtube": {
      "title": "One clear idea",
      "description": "A short story from the studio.",
      "hashtags": "#Storytelling",
      "visibility": "unlisted",
      "made_for_kids": false,
      "contains_synthetic_media": true
    },
    "linkedin": {
      "title": "One clear idea",
      "description": "What makes a short story useful?",
      "hashtags": "#Video",
      "visibility": "CONNECTIONS"
    }
  },
  "mode": "now",
  "due": 0,
  "consent": true
}
```

`mode` is `draft`, `now` or `schedule`. For schedules, `due` is an integer Unix timestamp in the future and at most 90 days ahead. Drafts may omit a destination/audience while being prepared. The completed local video must exist. Approval requires the supported adapter, enabled live gate, current destination, valid media and complete settings. Multi-platform preflight reports individual issues; an invalid platform blocks the complete approval request rather than silently submitting a subset.

Facebook/Instagram require `visibility: "public"`; the visible `is_ai_generated` boolean defaults to true. Instagram additionally accepts `share_to_feed` (default false). LinkedIn accepts `PUBLIC` or `CONNECTIONS`. YouTube requires the two boolean disclosures explicitly. Provider text is normalized once for combined captions and validated again before upload; it is never silently truncated.

Use a stable 8–160 character `Idempotency-Key` containing letters, digits, underscore, dot, colon or dash. Repeating the same workspace/key/payload returns the original job IDs. Reusing a key for another payload fails. The application permits at most 200 pending/draft/review jobs per workspace; the history response is limited to 500 entries.

## Draft editing and actions

`GET /api/publish` supplies a `revision` token. To edit:

```json
{"id":"job-id","revision":"last-read-revision","metadata":{"title":"Revised draft"},"target_id":null}
```

Send the complete desired metadata, not only a field patch. Editing is allowed only for a draft. If another editor changed it, reload and review instead of overwriting the newer version.

To submit an existing draft, send `POST /api/publish/action` with `id`, `action: "submit"`, complete `metadata`, current `target_id` and `consent: true`. Include the last-read `revision` to reject a job changed since the client reviewed it; the browser always supplies this field. Add `due` only when scheduling; omitted means now. `action: "retry"` uses the same fresh approval process but is limited to a `failed` job with `safe_retry: true`. `action: "cancel"` accepts only `draft` or `queued`; it does not cancel an already-running provider request or remove a remote post.

Cancellation through this endpoint is an Owner/Admin action even when an Editor originally prepared the draft. A bare legacy `submit` without consent is rejected. Changing only a destination concurrently is also detected by submit's final compare-and-swap check.

## Delivery state and evidence

| State | Meaning | Next action |
| --- | --- | --- |
| `draft` | Prepared locally; no publishing approval. | Edit/review and approve. |
| `queued` | Approved, awaiting due time and a worker lease. | Reschedule/cancel while undispatched. |
| `uploading` | A worker holds the initial delivery lease. | Wait for the durable outcome. |
| `processing` | A provider checkpoint is saved; status/finalization steps remain. | Worker polls; bounded read-only backoff on transient failures. |
| `published` | Provider-specific confirmation/acceptance recorded. | Open the provider link and review actual presentation. |
| `uploaded_private` | YouTube processing succeeded with actual Private audience. | Open as an authorized viewer. |
| `failed` | Preparation failed with no possible provider write. | When `safe_retry` is true, review and approve a retry. |
| `review` | Uncertain external effect, mismatched approval, revoked access or unresolved processing. | Inspect remote account; no automatic repeat upload. |
| `cancelled` | Cancelled locally before dispatch. | No remote deletion is attempted. |

`published` is not a uniform promise of publicly viewable content. LinkedIn records Posts API acceptance and a returned post URN, because public-read scopes are not generally supplied. Facebook checks the publishing phase and derives a canonical URL from the confirmed video ID. Instagram reads the returned media's permalink. YouTube reads processing and actual privacy. No visibility browser check is performed by these adapters.

Each request starts at most one independent job per selected platform. Worker concurrency defaults to two and can be 1–8. This is concurrent publishing, not a distributed transaction: platforms can have different results. The default 90-second lease can be configured from 30–600 seconds and renews while media processing/network operations run. Expired workers cannot claim later writes or overwrite newer results.

Before each external write the worker records the effect marker durably and rechecks its current lease, actor role, destination generation and operator gate. An ambiguous write cannot be retried automatically. Provider reads alone are eligible for five bounded backoff retries; processing is capped at 24 hours from initial dispatch, not from draft creation. Initial upload session URLs/tokens are not in checkpoints. Successful provider checkpoints are encrypted with `SOCIAL_TOKEN_KEY`.

## Upgrade behavior and current gaps

Five additive tables hold connection generations, discovered destinations, approval options, delivery checkpoints and idempotency requests. Existing account/media paths stay intact. Old unapproved queued jobs and interrupted legacy uploads enter review rather than silently gaining approval. Old drafts remain editable. Connectors that lack current scopes must be reauthorized.

TikTok/X uploads, LinkedIn organizations, remote deletion, provider webhook reconciliation, automatic partial-byte resume and an operator reconciliation UI are not implemented. Processing polling can recover after transient reads, but ambiguous effects remain a deliberate manual review boundary. Hosted services, real access grants and actual social publication still require a separately authorized deployment pilot.
