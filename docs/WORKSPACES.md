# Workspaces and team access

AI Reels Studio v2.0 separates the signed-in account from the workspace whose content is open. Use **Team & workspaces** (`/team.html`) to create a team, switch workspaces, create invitation links and manage members. Use **Account security** (`/account.html`) for email verification and password changes.

## Account, workspace and billing identities

| Identity | Meaning |
| --- | --- |
| Account ID / audit `actor` | The person who signed in. `/auth/me` always describes this account. |
| Workspace `id` | The namespace for projects, renders, reference styles, brands, campaigns, publishing records and connections. |
| Workspace `owner_uid` | The account that owns the workspace. Ownership is fixed in this release. |
| Workspace `billing_uid` | The owner's billing account, which funds this workspace. |

Every account has a personal workspace with the same ID as the account. This preserves existing content under its existing namespace. Personal workspaces remain private: their owner cannot invite members. A new team receives its own workspace ID and starts with the creator as its owner. Creating a team does not copy existing personal projects or connections.

A browser session initially selects its personal workspace. Workspace selection is stored against that session token, so separate signed-in sessions may select different workspaces. Tabs sharing one session cookie also share the selection.

## Roles

The server checks current membership and permissions. Hiding buttons in the interface is additional presentation behavior, not the authorization boundary.

| Action | Owner | Admin | Editor | Viewer |
| --- | --- | --- | --- | --- |
| View workspace content and download available outputs | Yes | Yes | Yes | Yes |
| Create/edit content, queue or retry renders, cancel renders | Yes | Yes | Yes | No |
| Create publishing drafts | Yes | Yes | Yes | No |
| Schedule/retry/manage publishing jobs | Yes | Yes | No | No |
| Connect/disconnect social accounts and request provider analytics sync | Yes | Yes | No | No |
| View member list, invitations and workspace audit history | Yes | Yes | No | No |
| Invite, change or remove Editors and Viewers | Yes | Yes | No | No |
| Invite, change or remove Admins | Yes | No | No | No |
| View full billing history and change billing plan | Yes | No | No | No |

The permission names returned by the API are `read`, `content.write`, `publish.write`, `connections.write`, `members.manage` and `billing.manage`. Every role includes `read`. An Editor has `content.write`; an Admin additionally has publishing, connection and membership permissions; the Owner additionally has billing permission.

Owners cannot be removed or demoted through member controls. Admins cannot manage other Admins or themselves as Admins. An owner must make those changes. A workspace Admin is distinct from a server administrator in `ADMIN_USER_IDS`; a team role never grants deployment diagnostics or server-wide account access.

These roles authorize application actions. They do not establish that a social provider has granted upload permission or that a publishing workflow has completed successfully.

## Invite a teammate

1. Open the team workspace and select **Create invitation link** with the intended account email and role.
2. Copy the returned link and share it with that person. The application creates a link for manual sharing; it does not send an invitation email.
3. The recipient signs in using that exact email address and verifies it through Account security.
4. The recipient opens `/invite.html?token=...` and confirms acceptance. The interface then switches to the joined workspace.

Invitation links contain a random one-use token, expire after seven days and are stored in the database only as hashes. The creation response is the only API response containing the raw token and URL; the invitation list does not expose them. A new invitation to the same email in the same workspace revokes earlier pending links. Acceptance requires a verified email even when development login does not require verification.

Acceptance checks the invited email, expiration, current invitation state and the inviter's current authority. Removing or demoting an inviter below Admin revokes their pending invitations. A revoked, expired or already accepted token cannot be reused. The invitation endpoint joins the workspace; the separate switch endpoint selects it. The supplied interface performs both steps.

Defaults are 10 owned team workspaces per account and 50 members plus active pending invitations per workspace. Operators can set `MAX_OWNED_WORKSPACES` (1–100) and `MAX_WORKSPACE_MEMBERS` (1–500). A recipient must still fit within the member limit when accepting.

## Shared render credits

All of an owner's personal and team workspaces draw from that owner's existing balance and active render allowance. Joining someone else's team does not spend the joining member's personal credits. Creating more team workspaces does not generate additional starter credit grants or multiply render concurrency.

The queue counts queued and rendering jobs across all workspaces mapped to the same billing owner. It reserves credits when work is accepted, charges on success and releases held credits on failure or cancellation. The existing cost rule is one credit per scene, plus one for each 3D scene. See [Billing](BILLING.md) for the accounting and test billing implementation.

Members can see the shared balance, available credits, held credits and usage. Only the workspace Owner receives the billing ledger, invoices and billing controls. Those owner records may cover the owner's other workspaces as well. Sandbox grants are simulation; the Stripe adapter is test-only.

## Switching and stale pages

Workspace pages load `/workspace-context.js`. It captures the selected workspace and attaches `X-Workspace-ID` to workspace API requests. After a different tab switches the same session, the earlier tab's next request carries the earlier workspace ID and receives:

```json
{"error":"Workspace changed in another tab. Reload before continuing.","code":"workspace_changed"}
```

That response has HTTP status `409`. Reload or explicitly select the intended workspace before retrying. Team mutations also require the header; a missing header receives `409` with `code: "workspace_header_required"`. Account and workspace selection endpoints do not require the header. API clients should obtain `/api/workspaces/current` and send the returned ID on every workspace request.

Removing a member does not silently select their personal workspace. Requests for the removed workspace fail with `403`, while `/api/workspaces` still lists accessible workspaces and exposes a `selection_error`. The person can open Team & workspaces and explicitly choose an accessible workspace. Removal does not delete existing workspace content or automatically cancel already queued jobs.

Workspace mutations recheck the session, selected workspace and current permission within the same write transaction used by membership and session changes. A cached role in a page cannot preserve revoked access. A password change or reset revokes all sessions, including their stored workspace selections; the next sign-in starts a fresh session.

## Operational notes

Workspace activity records the actor, workspace, action, object ID and timestamp. Member managers can read up to 200 recent entries for their workspace. Server administrators can read the server-wide list. Request bodies, passwords, invitation links and provider credentials are excluded. This is operational history; it is not a tamper-proof audit archive.

See [API v2](API_V2.md) for request/response shapes and [Account security](ACCOUNT_SECURITY.md) for verification, recovery, session revocation and private development mail. The implementation is in `gateway.py`, `workspaces.py`, `billing.py` and `account_security.py`.
