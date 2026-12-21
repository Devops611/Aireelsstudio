# v2.4 API — Model Connections and GPU bridge

These additions build on [API v2](API_V2.md), [video targets](API_V22.md), and
[narration pacing](API_V23.md). They add workspace text-model configuration,
Director routing, safe provenance, and an outbound inference worker protocol.
The capability is `text_generation`; the route name is `director`.

The new UI integrates **Creator and Batch production**. Strategy, Agent, and
Campaign APIs can also opt into the same connection route. Their retained UI
forms default to templates and do not provide the new model selector. This API
does not add image/video generation, TTS, embeddings, arbitrary tools, model
installation, or remote render execution. Full videos remain limited to
1–240 seconds under the existing exact/natural pacing rules.

## Authentication, scope, and response conventions

Browser/settings/generation requests use the existing `studio` session cookie,
workspace membership, and role checks. Send the selected `X-Workspace-ID`; a
mismatch returns `409 workspace_changed`, and a team mutation without the header
returns `409 workspace_header_required`. POST `Origin` must exactly match
`PUBLIC_ORIGIN` without its trailing slash. Browser fetch supplies Origin;
`workspace-context.js` pins UI requests to their selected workspace.

Worker endpoints under `/api/model-bridge/` instead require their own raw
`Authorization: Bearer <worker_token>` header. They are processed before browser
session/Origin handling. A browser cookie or workspace ID does not grant worker
authority. See the worker protocol below.

Success bodies are JSON except HTML, Markdown, or ZIP routes. Connection and
workspace IDs are 32 lowercase hexadecimal characters. Timestamps are Unix
seconds. JSON examples below contain placeholders and illustrative IDs; replace
them with actual values from the current workspace. No example specifies a
recommended or guaranteed-available model.

| Operation | Required workspace permission |
| --- | --- |
| Read capabilities, safe connections, route, guides, kit | `read` |
| Save, discover, test, disable/delete, change route, issue/revoke worker token | `connections.write` — Owner/Admin |
| Director, batch, optional Strategy/Agent/Campaign generation | `content.write` — Editor/Admin/Owner |

Authorization and connection/route revisions are checked before dispatch and
again before accepting a result. Do not retain a database write transaction
while waiting for external inference.

## Endpoint map

| Method and path | Success response | POST body limit |
| --- | --- | --- |
| `GET /api/models/capabilities` | `200` catalog below | — |
| `GET /api/models/connections` | `200 {"connections": [Connection, ...]}` | — |
| `POST /api/models/connections` | `200 {"connection": Connection}` | 24,000 bytes |
| `GET /api/models/route` | `200 {"route": Route, "server_default_available": boolean}` | — |
| `POST /api/models/route` | `200 {"route": Route}` | 4,096 bytes |
| `POST /api/models/action` | `200` action-specific response | 8,192 bytes |
| `GET /models` or `/models.html` | Scoped Model Connections HTML | — |
| `GET /api/models/bridge-kit` | Credential-free portable worker ZIP | — |
| `GET /guides/local-models` | Local/runtime setup Markdown | — |
| `GET /guides/kaggle` | Temporary-notebook setup Markdown | — |
| `GET /guides/gpu-bn` | Bengali setup Markdown | — |
| `POST /api/plan` | `200` validated Director plan, optionally `model_source` | 20,000 bytes |
| `POST /api/batch` | `201 {"batch_id": id, "jobs": [Project, ...]}` | 512 KiB |
| `POST /api/model-bridge/poll` | `200` worker job or `job: null` | 128 KiB |
| `POST /api/model-bridge/heartbeat` | `200 {"ok": true, "lease_seconds": 30, ...}` | 128 KiB |
| `POST /api/model-bridge/complete` | `200 {"ok": true}` | 128 KiB |

## Capability catalog

`GET /api/models/capabilities` reports:

```json
{
  "capabilities": ["text_generation"],
  "routes": ["director"],
  "task_label": "Text generation for scripts and storyboards",
  "limits": {
    "max_output_tokens": {"min": 128, "max": 8192, "default": 4096},
    "timeout_seconds": {"min": 10, "max": 120, "default": 90},
    "bridge_token_hours": {"min": 1, "max": 168, "default": 24},
    "max_connections": 16,
    "max_concurrent_calls": 2,
    "concurrency_scope": "api_process",
    "max_response_bytes": 524288
  },
  "network_policy": {
    "public_https_default": true,
    "local_requires_operator_allowlist": true,
    "redirects_allowed": false
  }
}
```

The actual response also contains `adapters` and `presets`. Adapter records have
`id`, `label`, `default_base_url`, `discovery`, and `credential_hint`. The four
adapter IDs are `openai`, `anthropic`, `gemini`, and `ollama`. Presets are
`compatible`, `openai`, `anthropic`, `gemini`, `ollama`, `vllm`, and `llamacpp`;
they supply configuration defaults, not model availability guarantees.

The two-call limit is a semaphore **per API process**, shared across its
workspaces, and covers connected generation, direct discovery, and bridge
waiting. It is not a cluster-wide distributed concurrency guarantee. A second
gateway process has its own semaphore.

## Connection schema and credentials

| Field | Meaning and bounds |
| --- | --- |
| `id` | Server-assigned connection ID. Include it for updates. |
| `name` | 1–100 characters. |
| `transport` | `direct` or `bridge`; default `direct`. |
| `adapter` | `openai`, `anthropic`, `gemini`, or `ollama`; bridge allows only `openai`/`ollama`. |
| `base_url` | Direct API root, at most 2048 characters. Must be empty/omitted for bridge. |
| `model` | Nonempty exact served model ID, at most 240 characters; Gemini normalizes a leading `models/` and applies its identifier validation. |
| `max_output_tokens` | JSON integer 128–8192, default 4096. A caller's internal lower limit can reduce it. |
| `timeout_seconds` | JSON integer 10–120, default 90; one inference deadline. |
| `json_mode` | Boolean, default false. Used by supported OpenAI-compatible, Gemini, and Ollama requests; Anthropic uses ordinary Messages output. |
| `token_parameter` | `max_tokens` or `max_completion_tokens`; default `max_tokens`. Used by the OpenAI-compatible adapter. |
| `api_version` | Anthropic date-shaped `YYYY-MM-DD`; preset/default `2026-10-21`. |
| `provider_workspace` | Optional Anthropic workspace header value, up to 160 letters/digits/underscores/hyphens. |
| `enabled` | Boolean, default true on create; preserved if omitted on update. |
| `expected_revision` | Required current integer revision for update/action; omitted or zero on create. Not returned as configuration. |
| `api_key` | Write only, up to 8192 characters without control characters. Omitted/empty update keeps the saved key. |
| `clear_api_key` | Write-only boolean. True removes a saved key; cannot accompany a nonempty replacement. |

A bridge has neither a saved provider API key nor a Studio-side inference URL.
Changing a direct connection to bridge clears its previous provider credential.
Keep a worker's local-runtime key on the worker host.

Public connection records include `revision`, `enabled`, `key_set`, `test`,
`discovery`, and `bridge`. They never include an API key, key prefix, worker
token, ciphertext, prompt, or raw provider error body. A direct example:

```json
{
  "connection": {
    "id": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    "name": "Workspace writer",
    "transport": "direct",
    "adapter": "openai",
    "base_url": "https://api.openai.com/v1",
    "model": "REPLACE_WITH_AVAILABLE_CHAT_MODEL_ID",
    "max_output_tokens": 4096,
    "timeout_seconds": 90,
    "json_mode": false,
    "token_parameter": "max_completion_tokens",
    "api_version": "2026-10-21",
    "provider_workspace": "",
    "revision": 1,
    "enabled": true,
    "key_set": true,
    "test": {"status": "never", "checked_at": null, "revision": null, "code": null, "message": ""},
    "discovery": {"status": "never", "checked_at": null, "revision": null, "code": null, "message": "", "models": []},
    "bridge": null
  }
}
```

`test` and `discovery` statuses are `never`, `passed`, or `failed`. Their
`revision` identifies the configuration actually checked. Discovery adds
`models: [{"id": "..."}]`; the current direct adapter returns a bounded first
list of up to 100 IDs and does not promise an exhaustive paginated catalog.
Manual model entry remains supported.

Bridge metadata replaces `bridge: null` with:

```json
{
  "online": false,
  "last_seen": null,
  "worker_id": null,
  "device": null,
  "token_set": false,
  "token_expires": null
}
```

`online` requires an enabled connection, an unexpired credential, and a heartbeat
within 60 seconds. `token_set` means a credential hash exists; check expiry and
online status separately. Worker/device metadata is self-reported.

### Create and update

`POST /api/models/connections`:

```json
{
  "name": "Workspace writer",
  "transport": "direct",
  "adapter": "openai",
  "base_url": "https://api.openai.com/v1",
  "model": "REPLACE_WITH_AVAILABLE_CHAT_MODEL_ID",
  "api_key": "REPLACE_WITH_PROVIDER_API_KEY",
  "token_parameter": "max_completion_tokens",
  "max_output_tokens": 4096,
  "timeout_seconds": 90,
  "json_mode": false,
  "enabled": true
}
```

Save returns `200 {"connection": Connection}`. It performs configuration
validation and storage, not discovery or inference. The network destination is
checked when a call is dispatched, so a saved URL is not proof of reachability.

Update using the current ID and revision, plus changed fields:

```json
{
  "id": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
  "expected_revision": 1,
  "timeout_seconds": 120
}
```

Every successful save increments the connection revision and clears previous
test/discovery evidence. Any existing bridge credential is revoked on save.
Fetch the current record after mutation; do not pair a new revision with old
form contents. Saving `enabled: true` re-enables a disabled, undeleted connection.
Disabled records count toward the 16-connection limit; deleted records do not.

## Explicit connection actions

`POST /api/models/action` requires `id`, `expected_revision`, and `action`:

```json
{
  "id": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
  "expected_revision": 2,
  "action": "test"
}
```

| Action | Behavior | Success body |
| --- | --- | --- |
| `discover` | Direct connection only; reads model list, not inference. Provider discovery has a maximum 30-second network deadline. | `{"connection": Connection}` |
| `test` | Runs one short real Director request and validates its storyboard. | `{"connection": Connection}` with new `test` evidence |
| `disable` | Increments revision, disables use, revokes bridge access, invalidates evidence. Retains a direct API key for later re-enabling. | `{"connection": Connection}` |
| `delete` | Removes it from public listing and removes saved credentials; an internal tombstone may remain. | `{"deleted": true, "id": "..."}` |
| `bridge_token` | Bridge only; issue/rotate a scoped worker token. Increments revision and invalidates prior work/evidence. | Token response below |
| `revoke_bridge` | Bridge only; remove worker credential and increment revision. | `{"connection": Connection}` |

A completed discovery/test can return **HTTP 200 with `status: "failed"` in
its evidence**. Inspect that field; HTTP success alone is not a passed test.
Authorization or stale-revision failures are error responses and cannot update
evidence for a newer configuration. Tests can consume provider usage. Reading
the page, catalog, route, or connection list never invokes a model.

Issue a bridge credential:

```json
{
  "id": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb",
  "expected_revision": 1,
  "action": "bridge_token",
  "expires_hours": 24
}
```

Response shape:

```json
{
  "connection": {},
  "worker_token": "SHOWN_ONCE_REUSABLE_WORKER_TOKEN",
  "expires_at": 1900086400
}
```

`connection` is the complete updated safe record; the empty object above is
only an abbreviation. `expires_hours` is an integer from 1 to 168, default 24.
The token is shown only in this issuance response and is **reusable**, not
single-use. Later GETs cannot recover it. The service stores its hash. Rotation,
revocation, connection edits, disable/delete, and expiry remove its authority.

## Workspace Director route

`GET /api/models/route` initially returns:

```json
{
  "route": {
    "revision": 0,
    "connection_id": null,
    "connection_revision": null,
    "connection": null
  },
  "server_default_available": false
}
```

Set a route with `POST /api/models/route`:

```json
{
  "connection_id": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
  "connection_revision": 2,
  "expected_revision": 0
}
```

The response is `200 {"route": Route}`. The route revision increments; the
embedded `connection` is its complete safe record. The connection must be
enabled. The route's `connection_revision` is resolved from that connection's
current settings; editing its configuration does not require selecting the
same route again. Generation must still supply the newly fetched revision.

To clear it, send `{"connection_id": null, "expected_revision": 1}` with the
current route revision. Clearing does not select another provider. Route changes
fence pending route-bound work; an old result cannot be accepted against the
new route. `server_default_available` is true only if both legacy server
environment variables `OPENAI_API_KEY` and `OPENAI_MODEL` are configured; it does
not mean a live inference test has passed.

## Director, batch, and producer requests

`provider` is always an explicit choice:

| Value | Behavior |
| --- | --- |
| `template` or omitted | Existing offline template planning. |
| `ai` | Existing operator-managed OpenAI environment path. |
| `connection` | Current workspace Director route; both revision fields below are required. |

For `connection`, send integer `model_route_revision` and
`model_connection_revision` from a recent GET route. Generation resolves only
the saved route. Request-level `api_key`, `base_url`, or model-ID fields are not
a mechanism to override its authority or provider selection.

`POST /api/plan` example:

```json
{
  "topic": "One useful creative habit",
  "audience": "New creators",
  "language": "en",
  "target_seconds": 60,
  "pacing_mode": "natural",
  "speed": 0,
  "provider": "connection",
  "model_route_revision": 1,
  "model_connection_revision": 2
}
```

The result retains `topic`, `audience`, `language`, `target_seconds`,
`pacing_mode`, `speed`, `source`, `scenes`, `fit_report`,
`estimated_speech_seconds`, `narration_budget_words`, and `warnings`. For a
connection request, `source` is `connection` and the gateway adds:

```json
{
  "model_source": {
    "connection_id": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
    "connection_revision": 2,
    "route_revision": 1,
    "adapter": "openai",
    "model": "REPLACE_WITH_AVAILABLE_CHAT_MODEL_ID",
    "transport": "direct"
  }
}
```

The model returns text containing a JSON object with `scenes`; one complete JSON
code fence is accepted. Director enforces valid transitions/visuals, scene and
narration budgets, complete narration, and the selected duration policy. It does
not execute returned tools or silently cut an oversized story. The fit report
remains a text heuristic; measured voice timing decides final render fit.

`POST /api/batch` accepts the same planning fields plus, for example:

```json
{
  "topic": "One useful creative habit",
  "audience": "New creators",
  "language": "en",
  "target_seconds": 60,
  "pacing_mode": "natural",
  "speed": 0,
  "count": 2,
  "style": "auto",
  "provider": "connection",
  "model_route_revision": 1,
  "model_connection_revision": 2
}
```

Batch supports 1–8 variations and binds one snapshot for all calls. After all
plans and project inputs validate, render reservations and jobs are committed
together. A later planning failure can still follow earlier billable inference;
it does not imply that no provider work occurred. Jobs carry the same safe
`model_source`. No model-connection batch idempotency guarantee is added in
v2.4; a deliberate duplicate submission can create another batch.

`POST /api/strategy`, `/api/agent`, and `/api/campaign` accept the three additive
fields `provider: "connection"`, `model_route_revision`, and
`model_connection_revision` alongside their existing bodies. All use the same
route binding and current-authorization checks. Connected Strategy/Campaign
planning is limited to eight generated items per request; Agent retains its
seven-video run limit. A stored Agent render action renders its reviewed script
without asking the model to rewrite it. These APIs retain their approval and
publishing behavior.

`POST /api/projects/quote` and `/api/projects` accept an optional `model_source`
with only the six fields shown above. It is bounded **informational provenance**,
not permission, a credential, or a cryptographic attestation. The Creator sends
it only while the generated narration remains unchanged. It is cleared after
manual narration edits or loading an edit copy.

### Deadlines and uncertainty

Connection inference has one configured deadline of 10–120 seconds, default 90.
Clients should allow that deadline plus 15 seconds. Batch clients allow
`count × timeout_seconds + 15` seconds: at most 975 seconds for eight calls.
Configure reverse-proxy request timeouts accordingly. Legacy `ai` uses its
existing server-side path rather than connection-specific settings.

Do not automatically retry generation or substitute another provider on failure.
A timeout, revoked lease, client disconnect, or stale-result rejection may
occur after inference has run. Check project/connection/runtime state before
deliberately making another request. The bridge may repeat a poll or identical
completion receipt for transport recovery; that does not authorize repeating
inference. Provider charges and local compute are independent of render credits.

## Outbound worker protocol

Use the bundled `scripts/gpu_bridge.py` when possible. Its fixed local runtime
configuration and bounded session behavior are documented in
[LOCAL_MODELS.md](LOCAL_MODELS.md) and [KAGGLE_BRIDGE.md](KAGGLE_BRIDGE.md).
The kit includes no secret, and jobs cannot provide a URL, credential, executable
command, model-install instruction, or video-render operation.

All three worker routes require POST, a JSON object, and exactly one bearer
header:

```http
Authorization: Bearer <worker_token returned by bridge_token>
Content-Type: application/json
```

Do not put the token in a query string. Browser session/Origin checks do not
replace this credential. The token resolves its workspace and connection
server-side; an arbitrary request workspace cannot expand its access.

### Poll and claim

`POST /api/model-bridge/poll`:

```json
{
  "worker_id": "worker-session-01",
  "model": "REPLACE_WITH_SERVED_MODEL_ID",
  "adapter": "openai",
  "device": "Operator-reported GPU device"
}
```

`worker_id` permits 1–80 letters/digits/periods/underscores/colons/hyphens.
Model/protocol must exactly match the saved bridge connection. Device text is
required, bounded to 120 characters, and is treated as a report from the worker.
Use a fresh identity for a new worker process; concurrent recent identities on
one connection are rejected.

When idle:

```json
{"job": null, "poll_after_seconds": 2}
```

When a job is claimed, the response has this shape; messages and identifiers are
illustrative:

```json
{
  "job": {
    "id": "cccccccccccccccccccccccccccccccc",
    "lease_token": "dddddddddddddddddddddddddddddddddddddddddddddddd",
    "deadline": 1900000090,
    "lease_seconds": 30,
    "model": "REPLACE_WITH_SERVED_MODEL_ID",
    "messages": [
      {"role": "system", "content": "The bounded Director instruction."},
      {"role": "user", "content": "The bounded planning input."}
    ],
    "max_output_tokens": 4096,
    "json_mode": false,
    "token_parameter": "max_tokens"
  },
  "poll_after_seconds": 2
}
```

Honor the returned absolute deadline and lease. Repeating an initial poll with
the same active worker identity can recover the same lease; it must not trigger
a second local inference for a job already being executed. The built-in worker
handles one inference at a time. The service bounds active bridge jobs to four
per workspace, in addition to the per-process model-call semaphore.

### Heartbeat

`POST /api/model-bridge/heartbeat` uses the same worker metadata. While a job is
running, also send `job_id` and `lease_token`:

```json
{
  "worker_id": "worker-session-01",
  "model": "REPLACE_WITH_SERVED_MODEL_ID",
  "adapter": "openai",
  "device": "Operator-reported GPU device",
  "job_id": "cccccccccccccccccccccccccccccccc",
  "lease_token": "dddddddddddddddddddddddddddddddddddddddddddddddd"
}
```

Success returns `{"ok": true, "lease_seconds": 30}` and the job's `deadline`
when renewing an active lease. Renewal cannot extend beyond that inference
deadline. An idle heartbeat may omit both job fields.

### Complete

`POST /api/model-bridge/complete` sends the matching worker/job/lease and exactly
one of `result` or `error`. Success example:

```json
{
  "worker_id": "worker-session-01",
  "job_id": "cccccccccccccccccccccccccccccccc",
  "lease_token": "dddddddddddddddddddddddddddddddddddddddddddddddd",
  "result": {
    "model": "REPLACE_WITH_SERVED_MODEL_ID",
    "text": "{\"scenes\":[{\"narration\":\"Choose one useful idea.\",\"transition\":\"fade\",\"visual\":\"orbit\"}]}"
  }
}
```

`result` permits exactly `text` and `model`; the model must match the connection.
Returned text still goes through Director validation. Failure sends a fixed
`error` code: `inference_failed`, `inference_timeout`, `invalid_response`,
`model_mismatch`, or `worker_stopping`. Do not send runtime tracebacks or secrets.

Accepted completion returns `{"ok": true}`. An identical completion receipt
can be repeated within its valid authority/deadline to resolve a lost response;
a changed receipt, wrong worker, obsolete configuration, expired lease, or late
completion is rejected. Failed/expired jobs are terminal, not automatically
requeued. Keep bounded transport receipt recovery separate from inference.

## Network, storage, and error handling

Direct dispatch requires public HTTPS by default, validates resolved addresses,
verifies TLS, and rejects redirects. URL userinfo, query strings, fragments,
invalid paths, and ambient HTTP proxy routing are not accepted. The operator
can allow an exact trusted HTTP/private origin through `MODEL_ALLOWED_ORIGINS`;
request fields cannot set it. Metadata, link-local, multicast, and unspecified
addresses remain blocked. See [the local setup guide](LOCAL_MODELS.md).

Credentials and bridge request/result envelopes are encrypted with
`MODEL_CONNECTION_KEY`, bound to their workspace/connection/job identities.
Production requires the explicit key. Development creates a private
`model-connections.key` under the state directory on initial use. Preserve the
original key with protected state backups; a missing/swapped key must not be
silently replaced. Worker credentials are hashed, and page/list responses do
not expose prompts, results, or secrets.

Errors return `{"error": "safe message", "code": "..."}` when a model-specific
code is available. Model configuration, stale revisions, busy calls, and provider
failures normally return `400`; invalid worker credentials return `403`.
Workspace/session/Origin errors retain the existing gateway statuses.

| Code | Recovery |
| --- | --- |
| `invalid_revision`, `connection_changed`, `route_changed` | Fetch current safe settings/route; review before another explicit request. |
| `route_unset`, `connection_unavailable` | Select an enabled connection in the current workspace. |
| `model_busy`, `bridge_busy` | Wait for active work to finish; no request was automatically retried. |
| `destination_blocked`, `redirect_blocked` | Correct the API root or use an operator-approved direct origin/bridge. |
| `authentication_failed`, `missing_credential` | Replace/check saved provider credentials and access scope. |
| `output_limit`, `invalid_response`, `unsupported_tool_call` | Adjust the model/settings/prompt for a bounded text storyboard. |
| `bridge_offline`, `bridge_worker_mismatch`, `bridge_worker_conflict` | Check worker heartbeat, configured model/protocol, and process identity. |
| `bridge_unauthorized` | Token expired, revoked, rotated, or belongs to unavailable connection. Issue a new one when intended. |
| `request_timeout`, `bridge_timeout`, `bridge_lease_lost`, `bridge_revoked` | Inference may already have run. Inspect state and retry only deliberately. |
| `encryption_unavailable`, `secret_unreadable` | Restore the correct protected encryption key/configuration. |

Provider response bodies and credentials are not included in these messages.
Client error text should be rendered as text, and connection responses should
never be treated as permission to execute model-supplied commands.

## Provider reference links

The implemented adapter shapes are documented by their providers:

- [OpenAI Chat Completions](https://platform.openai.com/docs/api-reference/chat/create)
- [Anthropic Messages](https://platform.claude.com/docs/en/api/messages/create),
  [API versioning](https://platform.claude.com/docs/en/api/versioning), and
  [key/workspace scope](https://platform.claude.com/docs/en/manage-claude/api-keys)
- [Gemini generateContent](https://ai.google.dev/api/generate-content),
  [model listing](https://ai.google.dev/api/models), and
  [API-key authentication](https://ai.google.dev/gemini-api/docs/api-key)
- [Ollama chat](https://docs.ollama.com/api/chat)
- [vLLM compatible serving](https://docs.vllm.ai/en/latest/serving/online_serving/openai_compatible_server/)
- [llama.cpp server](https://github.com/ggml-org/llama.cpp/blob/master/tools/server/README.md)

The application contract above is defined by this release's
[gateway](../gateway.py), [connection service](../model_connections.py),
[provider adapters](../model_providers.py), and
[Director](../director.py). Provider model names, access, runtime compatibility,
quotas, and account billing must be checked with the selected provider; the
preset catalog is not a universal-model support statement.
