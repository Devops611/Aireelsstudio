# v2.4 Model Connections contract

## Scope

Implement workspace text-model connections for AI Director and batch planning,
with provider APIs and an outbound worker for self-hosted/temporary GPU servers.
Current task capability is `text_generation` (Director route `director`). Other
media-generation protocols need separate adapters/workflows and must not appear
enabled. The existing four-minute render/pacing rules remain unchanged.

Direct adapters: `openai` (OpenAI-compatible Chat Completions), `anthropic`
(Messages), `gemini` (generateContent), `ollama` (native chat). A GPU bridge calls
the worker's fixed local OpenAI-compatible or Ollama server; no arbitrary remote
commands, model installs, file access, or video-render execution are in the job
protocol. GPU compatibility belongs to the chosen runtime/model/hardware.

## Connection fields

Public: `id`, `name`, `transport` (`direct` or `bridge`), `adapter`, `base_url`,
`model`, `max_output_tokens` (128–8192, default4096), `timeout_seconds` (10–120,
default90), `json_mode` (bool, defaultfalse), `token_parameter`
(`max_tokens` or `max_completion_tokens`; defaultmax_tokens), `api_version`
(Anthropic YYYY-MM-DD, default2026-10-21), `provider_workspace` (optional
Anthropic workspace header), `revision`, `enabled`, `key_set`, `test` and
`discovery` evidence, and bridge availability metadata. Presets may select a
different documented token parameter. Blank model IDs are invalid; discovery is
optional and manual IDs always work if the selected adapter/model supports chat.

Write-only `api_key`: on update absent/empty keeps the saved credential;
`clear_api_key:true` explicitly removes it. No key/prefix returns via GET,
provenance, logs, worker tasks or project data. Create/update/disable/delete use
expected revisions. Configuration changes invalidate test/discovery evidence.
Bridge connections do not store a cloud API key or Studio-side inference URL.
Their model and adapter must match the worker's configured model/runtime.

## Roles and storage

Reuse existing permissions: read for sanitized configuration/status;
connections.write for save, discover, test, route and worker-token actions;
content.write for generation. Use fresh scoped authorization before every
dispatch and again before accepting its result. Never keep the DB write lock
open across a provider call or bridge wait.

Add model_connections, model_routes and model_bridge_jobs tables. Encrypt
credential/request/result envelopes with MODEL_CONNECTION_KEY, binding workspace,
connection and (where applicable) job identity. Development uses a private local
key file; production requires the explicit shared key when this feature is used.

## HTTP interfaces

- GET /api/models/capabilities -> adapter catalog, supported task, bounds.
- GET /api/models/connections -> {connections:[safe records]}.
- POST /api/models/connections -> save/create with expected_revision on update.
- GET /api/models/route -> {route:..., server_default_available:bool}.
- POST /api/models/route -> {connection_id,connection_revision,expected_revision}.
  A null connection unsets the workspace route; no silent provider fallback.
- POST /api/models/action -> {id,expected_revision,action,...}, with actions
  `discover`, `test`, `disable`, `delete`, `bridge_token`, `revoke_bridge`.
  Test performs a small actual Director request and validates its storyboard.
  Discovery proves only a successful model list. Page loads never invoke a model.
- GET /models (and /models.html) -> scoped Model Connections UI.
- GET /api/models/bridge-kit -> authenticated portable worker ZIP (no keys).

Bridge endpoints are POST /api/model-bridge/poll, /heartbeat, /complete. These use
only Authorization: Bearer <worker_token> before browser session/origin handling;
token authority is limited to its one connection. All browser settings endpoints
retain normal origin/session/workspace checks.

Bridge token: random, hashed in DB, shown once, reusable until revoked/rotated or
expired (default24hours, selectable1–168hours). Never label it single-use.

Poll body: {worker_id,model,adapter,device}. Response: {job:null,poll_after_seconds}
or {job:{id,lease_token,deadline,lease_seconds,model,messages,max_output_tokens,
json_mode,token_parameter},poll_after_seconds}. Heartbeat includes the same worker
metadata and optional job_id/lease_token. Complete includes worker_id, job_id,
lease_token and either result:{text,model} or a safe fixed error code. The worker
never accepts a URL or executable command from a job.

## Routing and inference

`provider: template` retains offline templates; `provider: ai` retains explicitly
selected operator-managed OpenAI environment behavior. New `provider: connection`
uses the workspace Director route, with request `model_route_revision` and
`model_connection_revision` for staleness detection. A batch resolves one snapshot
and must not silently switch connections between variations.

Director receives an internal callback `generate(messages,max_output_tokens=...)`
that returns bounded assistant text. The callback and secrets are never serialized.
Use existing Director validation after parsing strict JSON (optionally one JSON
code fence). Generated plans retain safe provenance in `model_source`:
connection_id, connection_revision, route_revision, adapter, model, transport.

Direct requests and bridge waits use one configured deadline per inference.
Client timeouts allow that deadline plus a small HTTP margin; batch permits the
explicit count's bounded calls and reports uncertain timeout honestly. No silent
provider fallback or automatic inference retry. Provider usage is external to
Studio render credits. A timed-out/disconnected inference may already have run.

Bridge jobs are leased and bounded. Lease expiry/deadline/revocation produces a
terminal failure, never automatic requeue. Late or wrong-generation completion
is fenced. Validate requesting actor/session/workspace/connection before claim
and acceptance. Encrypt queued prompts/results and purge expired plaintext
material from temporary objects; never expose job content through status listing.

## Provider module boundary (root-owned model_providers.py)

- catalog() -> serializable adapter/limit metadata.
- validate_config(data) -> canonical nonsecret config; syntax only, no request.
- generate(config, api_key, messages, *, max_output_tokens=None) -> text.
- discover(config, api_key) -> [{id: model_id}, ...].
- ModelProviderError(ValueError) exposes safe code/message only.

Transport: verified HTTPS to public destinations by default; reject URL userinfo,
queries/fragments, invalid paths, redirects, nonpublic DNS answers and proxy-env
routing. Connect to a validated resolved IP with original TLS hostname. The
operator may set MODEL_ALLOWED_ORIGINS to exact origins for trusted HTTP/private
endpoints. Never accept that override in a request. Metadata/link-local/multicast
addresses remain blocked. Limit response bytes and overall time; no auto retry.

## Deliverables and evidence

Working dashboard/creator/batch integration, provider contract tests, permission/
secret/revision tests, real local stub-provider HTTP rehearsal, portable bridge
end-to-end rehearsal, local-model/Kaggle/any-compatible-GPU guides and a clean
Kaggle notebook with no credentials or stored outputs. Hardware/runtime reports
are observations, not proof that a selected model fits. No fixed free-hour or
universal-GPU guarantee; no quota bypass or automatic notebook restart.
