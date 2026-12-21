# API v2: accounts, workspaces and diagnostics

This documents the retained v2.0 account/workspace gateway additions and content permissions. See [API_V21.md](API_V21.md) for current publishing consent, draft revisions, discovered destinations and delivery states. Paths are relative to `PUBLIC_ORIGIN`. JSON examples use illustrative IDs, not usable credentials or invitation tokens.

## Request conventions

- Authentication uses the `studio` session cookie. Registration and sign-in set it; sign-out, password reset and password change clear the caller's cookie. It is HttpOnly, SameSite=Lax, lasts up to 24 hours and is Secure when `SECURE_COOKIE=1` (required by production startup policy).
- POST requests require an `Origin` header exactly matching `PUBLIC_ORIGIN` without its trailing slash. The signed billing webhook is the separate exception. Browser `fetch` supplies the Origin automatically for these POSTs.
- Send a JSON object, including `{}` for empty account actions. The account, workspace-management and diagnostic POST routes accept at most 4,096 bytes. Requests must supply one Content-Length, with no Transfer-Encoding. Browser clients calculate Content-Length themselves.
- Workspace APIs should receive `X-Workspace-ID: <current workspace id>`. A mismatch receives `409`; team mutations require the header. Account routes, workspace listing/current/create/switch/accept and server administration are independent of this header.
- IDs for accounts and workspaces are 32 lowercase hexadecimal characters. Public timestamps are Unix seconds. Do not log passwords, cookies, verification/reset tokens or invitation URLs.

Responses are JSON unless documented as a page, download or redirect. Error bodies contain `error` and sometimes `code`. Relevant statuses are `400` for invalid input/credentials or conflicting operations; `401` for missing login; `403` for Origin, permission or verification denial; `409` for workspace mismatch; `429` for rate limits; and `503` for unavailable service/configuration. A revoked session detected inside a protected mutation returns `403` with `code: "permission_denied"`; a later unauthenticated request normally returns `401`.

## Accounts

| Method and path | JSON input | Success response |
| --- | --- | --- |
| `POST /auth/register` | `{"email":"creator@example.com","password":"a-long-password"}` | `200`, session cookie and the sign-in result below. Creates a personal workspace and attempts to queue verification mail. |
| `POST /auth/login` | Same fields | `200`, session cookie and the sign-in result. |
| `POST /auth/logout` | `{}` | `200 {"ok":true}` and cleared cookie. Revokes this session. |
| `GET /auth/me` | None | Account profile below. |
| `GET /api/account` | None | Profile plus `active_sessions` and `mail_mode`. |
| `POST /auth/forgot` | `{"email":"creator@example.com"}` | `200 {"ok":true,"message":"If that email is registered, a password reset link will be sent."}` |
| `POST /auth/resend-verification` | `{}` | `200 {"ok":true,"message":"If verification is needed, an account verification link will be sent."}`; requires a live session. |
| `POST /auth/verify` | `{"token":"<verification token>"}` | `200 {"ok":true,"message":"Email verified. You can return to your workspace."}` |
| `POST /auth/reset` | `{"token":"<reset token>","password":"a-new-long-password"}` | `200`, `ok: true`, password-update/sign-in message and cleared cookie. |
| `POST /auth/change-password` | `{"current_password":"a-long-password","password":"a-new-long-password"}` | `200`, `ok: true`, password-change/sign-in message and cleared cookie; requires a live session. |

Sign-in result:

```json
{
  "ok": true,
  "verification_queued": false,
  "email_verified": false,
  "verification_required": true
}
```

`verification_queued` is false for ordinary login. Registration sets it true if the verification request function completes; it is not confirmation of SMTP delivery. A throttled or unnecessary resend also returns the generic acknowledgement.

Account profile:

```json
{
  "id": "11111111111111111111111111111111",
  "email": "creator@example.com",
  "is_admin": false,
  "email_verified": false,
  "verified_at": null,
  "password_changed_at": null,
  "verification_required": true
}
```

The additional `/api/account` fields are an integer `active_sessions` and a configured `mail_mode` such as `file` or `smtp`. Account identity remains the signed-in person even while a team workspace is selected.

### Token and session behavior

`GET /account/verify?token=...` and `GET /account/reset?token=...` serve confirmation pages without consuming tokens. The pages submit the corresponding POST only after the person confirms. Verification links expire after 24 hours; recovery links expire after 30 minutes. Tokens are purpose-bound, one-use and replaced by the newest request. Responses do not return those raw tokens.

The forgot-password response is uniform for invalid, unknown, throttled and mail-unavailable requests. It does not change or lock the account. Request limits are persistent across gateway processes; verification/recovery also have a per-identity limit of three links per hour.

Password reset proves control of the current email address, marks it verified, rotates the password salt/hash and revokes every session and outstanding account token. Password change requires the current password and performs the same revocation without establishing email verification. Both require a new sign-in. Session issuance atomically rechecks the validated credentials so an in-flight old-password login cannot create a new session after rotation.

With `REQUIRE_EMAIL_VERIFICATION=1`, account/profile/recovery routes remain accessible, while workspace and administrative APIs reject unverified users with `403` and `code: "verification_required"`. Invitation acceptance always requires a verified email, including development mode. See [Account security](ACCOUNT_SECURITY.md) for delivery configuration and the private development mailbox.

## Workspace control

These routes operate on account identity. Create/accept do not require membership in a previously selected workspace and do not require `X-Workspace-ID`.

| Method and path | JSON input | Success response |
| --- | --- | --- |
| `GET /api/workspaces` | None | `{"items":[Workspace],"current":Workspace|null,"selection_error":null|string}` |
| `GET /api/workspaces/current` | None | Current `Workspace`; returns `403` if its membership is no longer valid. |
| `POST /api/workspaces/create` | `{"name":"Studio North"}` | `201 Workspace`. Name: 1–100 characters. Does not switch automatically. |
| `POST /api/workspaces/switch` | `{"workspace":"22222222222222222222222222222222"}` | `200 Workspace`, persisted for this session. |
| `POST /api/workspaces/accept` | `{"token":"<invitation token>"}` | `200 Workspace`, after joining with the verified invited email. Does not switch automatically. |

`Workspace` shape, illustrated for an Editor:

```json
{
  "id": "22222222222222222222222222222222",
  "name": "Studio North",
  "owner_uid": "11111111111111111111111111111111",
  "kind": "team",
  "created": 1797206400,
  "role": "editor",
  "permissions": ["content.write", "read"],
  "billing_uid": "11111111111111111111111111111111"
}
```

`kind` is `personal` or `team`. A personal workspace's ID equals its owner's account ID. `permissions` is a sorted list. Read [Workspaces](WORKSPACES.md) for the complete role matrix and shared billing behavior.

### Member and invitation management

These endpoints apply to the selected workspace and require `members.manage`. Mutations need `X-Workspace-ID` for team workspaces. Admins may manage Editors and Viewers; only the Owner may manage Admins. Ownership cannot be transferred or removed through these endpoints.

| Method and path | JSON input | Success response |
| --- | --- | --- |
| `GET /api/workspaces/members` | None | `{"workspace":Workspace,"members":[Member],"invites":[Invitation]}` |
| `POST /api/workspaces/invite` | `{"email":"teammate@example.com","role":"editor"}` | `201` creation result below. Roles: `admin`, `editor`, `viewer`. Team workspaces only. |
| `POST /api/workspaces/member` | `{"member":"33333333333333333333333333333333","role":"viewer"}` | `200 {"ok":true}`. Use `role: "remove"` to remove membership. |
| `POST /api/workspaces/revoke-invite` | `{"id":"44444444444444444444444444444444"}` | `200 {"ok":true}`. Accepted invitations must be handled through membership instead. |
| `GET /api/workspaces/audit` | None | Array of up to 200 audit records for the selected workspace. |

`Member` fields: `id`, `uid` (same account ID), `email`, `role`, `created`.

`Invitation` list fields: `id`, `email`, `role`, `expires`, `created`, `status`, `created_by`. Display status is `pending`, `accepted`, `revoked` or `expired`. List responses do not contain usable tokens or links.

Invitation creation result:

```json
{
  "id": "44444444444444444444444444444444",
  "workspace_id": "22222222222222222222222222222222",
  "email": "teammate@example.com",
  "role": "editor",
  "token": "<one-use invitation token>",
  "url": "https://studio.example.com/invite.html?token=<one-use invitation token>",
  "expires": 1797811200,
  "delivery": "manual",
  "note": "Share this link with the invited email owner. No message has been sent."
}
```

Copy the returned link before navigating away. It expires after seven days; re-inviting that email revokes its earlier pending links. Invitations are manually shared. No invitation email is sent by this endpoint.

### Workspace headers and revoked access

A mismatched `X-Workspace-ID` returns `409` with `code: "workspace_changed"`. A missing header on a team mutation returns `409` with `code: "workspace_header_required"`. The header does not select a workspace; use `/api/workspaces/switch` first. Older pages should reload after a switch in another tab.

If a member loses access to the selected workspace, the server does not silently route their action to a personal workspace. `/api/workspaces` returns accessible items with `current: null` and an explanatory `selection_error`; the person can then explicitly switch. Workspace mutation transactions recheck the live session, persisted selection and permission. Password rotation revokes the session and removes its selection as well.

## Existing content and billing endpoints

Content remains addressed by the selected workspace. The account cookie identifies the acting person, while project/job ownership uses the workspace ID. `/api/overview` now includes `user` (account profile), `workspace`, `workspaces`, `billing`, `queue`, `projects`, `plans`, `storage`, `database`, `version` and `capabilities`.

| Permission | Existing protected actions |
| --- | --- |
| `read` | Workspace project/style/brand/campaign/agent/analytics/publishing/connection reads; available project downloads; billing balance view. |
| `content.write` | Project submission/batches/retry/cancel; AI plan request; reference-style upload; brands/campaigns/agent/strategy actions; manual analytics recording; publishing drafts. |
| `publish.write` | Non-draft publishing creation, publishing actions and calendar rescheduling. |
| `connections.write` | Social authorization/disconnection and provider analytics sync. |
| `billing.manage` | Sandbox plan changes and configured test checkout/portal actions. |

Quotes and calendar plan previews do not persist changes and are available to members. A permission only authorizes the application route; it does not verify a remote provider, send a post by itself or establish live payment support.

`GET /api/billing` returns the owner's billing account as seen through the selected workspace. For non-Owners, its exact fields are `plan`, `balance`, `available`, `reserved`, `used`, `mode`, `can_manage: false` and `shared_pool`. Owners receive those fields plus the existing billing detail fields, including ledger, invoices, catalog, limits, subscription information and checkout/portal readiness. `shared_pool` is true for a team workspace. The balance and render quota are shared across every workspace funded by that owner.

## Server administration and readiness

Server administration requires the signed-in account ID in `ADMIN_USER_IDS`. A workspace Admin role is insufficient. When verification is globally required, server administrators must also verify their email. Administrative routes do not require membership in a selected team.

| Method and path | JSON input | Result |
| --- | --- | --- |
| `GET /api/admin` | None | Existing billing, queue and storage summary plus `database`, `accounts_count`, `workspace_count`, and `users`/`accounts` (same account-list data). |
| `GET /api/admin/audit` | None | Array of up to 200 recent server-wide audit records. |
| `GET /api/admin/readiness` | None | Current local checks, offline configuration checks and available cached remote evidence. Does not initiate remote probes. |
| `POST /api/admin/readiness/run` | `{"probe":"mail"}` | Runs one allowlisted probe and records a sanitized result. Omitting `probe` defaults to `all`. |

Allowed probes are `database`, `state`, `renderer`, `workers`, `mail`, `stripe`, `storage`, `oauth`, `production_config` and `all`. Explicit runs are limited to six per administrator per minute.

A readiness report contains:

```text
checked_at, environment, checks, available_probes,
local_pilot_ready, ready_for_pilot, production_config_valid,
configuration_issues, required_external_probes, network_requested,
verification_ttl_seconds, end_to_end_verified,
production_release_verified, scope_note, last_runs
```

Each check has `id`, `name`, `status`, `detail`, `checked_at`, `verified_at`, `scope` and `cached`, plus probe-specific facts. Status is one of `not_configured`, `configured`, `passed`, `failed`, `not_tested` or `stale`. Configuration findings have `code`, `message` and `severity`. `last_runs` contains up to ten recent explicit runs. A run result contains `id`, `actor`, `probe`, `checked_at`, `network_requested` and `checks`. `network_requested` marks a remote-capable probe selection, even if its current mode causes no connection.

The distinctions are deliberate:

- `local_pilot_ready` requires current database, state, renderer-tool and worker-heartbeat checks to pass. It does not prove a completed render.
- `production_config_valid` validates settings. It does not certify deployment behavior.
- `ready_for_pilot` additionally considers the selected operating modes, required remote read checks and, in production, configuration policy.
- `end_to_end_verified` and `production_release_verified` remain false. SMTP delivery, payment processing, archive writes/restores and social publishing are not certified by these probes.

An explicit mail check performs SMTP TLS/configured authentication/NOOP without sending a message. Stripe checks read test account/price metadata without creating Checkout or a payment. S3 checks HeadBucket without uploading or deleting objects. OAuth checks inspect configuration and do not call social APIs. Remote evidence expires after one hour or when relevant configuration changes; rerun a stale check. Responses do not expose credentials, recipient addresses, raw provider replies or configuration fingerprints.

Audit records have `id`, `actor`, `workspace`, `action`, `object_id` and `created`. They are operational history, not a tamper-proof archive. Raw request bodies and secrets are not stored in them.

Finally, public `GET /healthz` returns `{"ok":true,"version":"2.2.0"}`. `GET /readyz` verifies a database query and returns `{"ok":true,"database":"sqlite"}` or `"postgres"`. These probes are intentionally narrower than the administrator readiness report.
