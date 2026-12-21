# AI Reels Studio v2.4.0 — Model Connections & GPU Bridge

Release date: **15 December 2026 · Asia/Dhaka**

Status: **Runnable private-pilot build with local end-to-end and PostgreSQL validation.**

## Outcome

Workspace owners can connect a text model using its API protocol, base URL,
model ID and API key. Editors can select that workspace model in Creator or
Batch production to generate complete scripts and storyboards. An outbound
bridge connects a compatible model running on a local computer, rented GPU
server or temporary notebook such as Kaggle.

The video system still supports **one complete script and a chosen duration
from 1 to 240 seconds**, with Exact length or Natural narration pacing. The
model prepares text; existing rendering workers create the video. Connecting
a model does not move FFmpeg rendering onto its GPU.

## Implemented features

| Feature | Behavior |
| --- | --- |
| Model Connections dashboard | Create, edit, enable/disable and delete workspace connections; select one Director route; inspect safe test/worker status. |
| Provider protocols | OpenAI-compatible Chat Completions, native Anthropic Messages, Gemini Developer generateContent and native Ollama chat. |
| Presets | Custom compatible API, OpenAI, Anthropic, Gemini, Ollama, vLLM and llama.cpp; exact model availability is discovered or entered. |
| Explicit discovery | Bounded model list; manual IDs remain supported. Discovery is separate from successful script generation. |
| Director test | A real small request whose storyboard must pass the actual Director validator. Evidence is bound to the tested revision. |
| Director and batch | Explicit Workspace text model choice. One batch retains one connection/route snapshot; stale results fail clearly. |
| Planning APIs | Strategy, Agent and campaign APIs can opt into that route. Existing forms retain template planning. Approved Agent rendering carries the prepared script and provenance. |
| Provenance | Six safe model-source fields on plans and render specs. Creator clears its copy after narration edits. Metadata is informational, not authority. |
| Portable bridge | Fixed Studio HTTPS address and fixed local OpenAI-compatible/Ollama endpoint; outbound polling, one inference at a time and renewable leases. |
| Worker lifecycle | Heartbeat status, bounded session duration, scoped expiring tokens, rotation/revocation and terminal expired leases. |
| Setup assets | Source-only portable ZIP, read-only doctor, clean Kaggle notebook, API/setup docs and Bangla GPU guide. |

The implemented capability is **text generation**. Image/video generation,
remote TTS, transcription, embeddings and tools require their own adapters.
The chosen text model must return usable JSON storyboards; valid credentials
or a model listing do not establish that capability.

## Access, credentials and request behavior

Owners/Admins manage/test connections, routes and worker tokens. Editors can
generate; Viewers see safe configuration/status. The service checks actor,
session, workspace and connection/route revisions before and after inference.
Batch, Agent and campaign writes make a final check in their persistence
transaction. Database transactions are not held during remote computation.

Provider keys and pending bridge prompts/results use authenticated encrypted
envelopes bound to workspace/connection/job identities. Worker tokens are
hashed; runtime keys stay on the worker machine. Public records return neither
keys nor prefixes. A successful response that echoes the normalized API key
is rejected. Errors use fixed safe messages instead of raw provider bodies.

Workspace transport defaults to public HTTPS. Local/private origins require
an operator allowlist or bridge. Link-local and known metadata destinations,
including AWS's IPv6 IMDS address, remain blocked under that allowlist. DNS
answers are checked and connections are pinned while retaining the original
TLS hostname. Redirects and ambient proxies are not used. Size and absolute
time limits include slow headers/bodies. The portable worker uses the same
bounded DNS/pinned connection foundation for its Studio requests.

The retained **Server default AI** option uses the legacy operator-configured
`OPENAI_API_KEY`/`OPENAI_MODEL` path. The new transport and two-call gate apply
to **Workspace text model** connections. Offline templates remain an explicit
choice; there is no implicit fallback between these choices.

### Practical limits

- **16 connections per workspace** and **two concurrent model operations per
  API process**, shared across that process's workspaces; not a cluster quota.
- Configured inference deadline **10–120 seconds**, default 90.
- Maximum output setting **128–8192 tokens**, default 4096; bounded text and
  maximum provider response **512 KiB**.
- Batch **1–8 videos**; connected strategy/campaign requests also cap at eight.
  Agent retains seven. Client deadlines cover sequential calls plus a margin,
  up to 975 seconds for eight calls.
- Worker token lifetime **1–168 hours**, default 24. A token is shown once but
  remains reusable until expiry, revocation, rotation or a connection edit.
- One inference at a time per bridge worker and a bounded durable queue.

Lost poll responses can recover the same active lease. An identical accepted
completion can be acknowledged again. **Inference is never automatically
repeated.** Deadline/lease expiry is terminal. Already-sent computation may
finish locally after cancellation, but stale results cannot be accepted.
Worker settings do not override GPU hosting quotas.

## Verification

### Full suite

**492 unittest cases passed, with zero failures, errors or skips:** 78 additional
cases over v2.3. The complete invocation including discovery took 100.352
seconds; unittest reported 99.842 seconds for execution. The 139 files in the
captured Python/JavaScript/HTML/CSS/Compose snapshot remained unchanged.

The independently running database rehearsal script is covered by its own
receipt rather than the full-suite snapshot. The final package manifest
inventories every packaged file.

New cases cover four protocols over real loopback HTTP; gateway authentication
and roles; stale results; credential encryption/redaction/echo rejection;
unsafe destinations and slow-drip deadlines; bridge leases and separate
credentials; the actual worker CLI process; token/session/member revocation;
and Director-to-project propagation. The new frontend wrapper executes ten
production-JavaScript contract groups using controlled DOM/network doubles.
Those groups are included in the suite count; they are not browser rendering
tests. Existing duration, captions, queue, billing, publishing and account
regressions also pass.

### Actual media acceptance

Two videos passed through authenticated HTTP, the model adapter/bridge,
Director, durable queue, offline English narration and FFmpeg. Inference used
a deterministic loopback storyboard fixture. The bridge ran in a separate
process using native Ollama protocol.

| Path | Pacing | Selected limit | Actual duration | Frames | Size |
| --- | --- | ---: | ---: | ---: | ---: |
| Direct OpenAI-compatible fixture | Exact | 17 seconds | 17.000000 s | 510 | 2,475,950 bytes |
| Portable bridge → native Ollama fixture | Natural | 17 seconds | 7.766667 s | 233 | 1,953,888 bytes |

Both are **1080 × 1920, 30 fps, H.264 video with 48 kHz stereo AAC**. Complete
narration and provenance are preserved; keyframe gaps are at most two seconds.
Four sandbox render credits were captured with zero reservations remaining.
Token revocation stopped the bridge with its documented authorization-failure
exit code. The run took 25.242 seconds; this is an observation, not a throughput
guarantee.

This validates application/protocol/media behavior, **not a real GPU benchmark
or paid-provider test**. Prior four-minute exact/natural evidence remains in
`validation/previous-v2.3/`. The rendering worker, queue, duration policy and
voice/timeline core are unchanged by v2.4.

### Database and upgrade

The same **27 model-service cases passed on PostgreSQL 16.2** with psycopg
3.3.10. They are a second backend run, not 27 additional distinct unit cases.

- An actual v2.3 process produced a populated 36-table SQLite fixture. The
  additive upgrade created 39 tables while preserving all old rows, encrypted
  blobs and statuses. Its existing session/workspace could then configure and
  use a model connection against a controlled response.
- Populated v2.3 and v2.4 SQLite sources migrated to fresh 39-table PostgreSQL
  databases. All rows/blobs/statuses matched, source files remained unchanged,
  dry runs created no destination tables and repeated apply was rejected.
- Eight concurrent PostgreSQL initializations passed.
- Separate OS processes sharing PostgreSQL exercised bridge claim, heartbeat,
  same-lease recovery, idempotent completion and encrypted result purge.

No cloud deployment or real GPU inference was performed by these checks.

## Start using it

1. Start Studio using [README.md](README.md).
2. Open **Model Connections**. Save a direct provider connection or a bridge
   connection with the exact adapter/model ID served by your local runtime.
3. For a bridge, download the portable kit, keep the token in the GPU host's
   environment/secret store and start the worker beside that runtime.
4. Run **Test Director**, save the Director route and select **Workspace text
   model** in Creator or Batch production.
5. Generate/review the script and render at 1–240 seconds. Publishing remains
   a separately reviewed action.

Guides: [Model Connections](docs/MODEL_CONNECTIONS.md),
[API](docs/API_V24.md), [বাংলা GPU guide](docs/GPU_GUIDE_BN.md),
[local runtimes](docs/LOCAL_MODELS.md), [Kaggle](docs/KAGGLE_BRIDGE.md).

## Upgrade and operational limits

Stop old application and bridge processes, then back up complete state and
original keys. v2.4 adds `model_connections`, `model_routes` and
`model_bridge_jobs`. Keep a stable `MODEL_CONNECTION_KEY` on every API host.
Development's private `model-connections.key` is in the state volume;
environment-managed keys need explicit preservation. Reconnect restored
workers deliberately without replaying uncertain inference.

Kaggle needs available hardware, compatible runtime/model/memory and outbound
access to Studio's reachable HTTPS origin. The notebook has empty outputs and
disabled startup defaults; it does not install a model automatically. No quota
bypass or GPU-hour guarantee is included. Its syntax and extraction behavior
were tested locally, but it was not run in a real Kaggle session. This host had
no NVIDIA/runtime binaries for a GPU benchmark.

No live provider keys, GPU account or social credentials were supplied. Real
model inference, Bengali TTS, online voice, external SMTP, live social uploads,
real payments, S3 writes and public deployment were not exercised. TikTok/X
upload adapters, native HyperFrames execution and production SaaS operations
remain outside the completed scope. Destination publishing limits still apply
to a Studio video, including a four-minute one.

## Evidence

- `validation/release-validation.json`: combined release receipt.
- `validation/unit-tests.json`, `unit-tests.txt`, `source-snapshot.json`: full
  suite and unchanged source hashes.
- `validation/model-connection-acceptance.json`: real media pipeline receipt.
- `validation/model-database.json`, `model-database-tests.txt`: SQLite upgrade,
  PostgreSQL migration and cross-process bridge evidence.
- `demo/AI-Reels-Studio-v2.4-*`: actual MP4s, captions, project JSON and manifests.
- `MANIFEST.json`: complete source-package size and SHA-256 inventory.

Historical evidence stays labeled by release. No external message, real
charge, social post or cloud deployment was made for this build.
