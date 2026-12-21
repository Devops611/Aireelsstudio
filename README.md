# AI Reels Studio v2.7 — Studio Workbench

An integrated editing workspace: **Library on the left, completed-video preview in the center, a linked scene timeline below, and AI Director / export review on the right**. Sign in at `/` or open `/studio`. The administration dashboard remains at `/dashboard`; the classic creator is at `/creator`.

## New in v2.7

| Area | Implemented behavior |
| --- | --- |
| Workbench layout | Light editor with panel rail, searchable assets, real completed-video preview, render activity, Director and production review. Responsive styles are included; real-browser desktop/mobile layout QA remains pending in this build environment. |
| Visual imports | Upload PNG/JPEG images and supported MP4/MOV/WebM clips. Select an asset for a scene, choose cover/contain and a video source start. Every completed render uses validated, immutable workspace-owned media. |
| Linked timeline | V1 visuals, A1 narration, A2 generated music, A3 generated cut effects and CC captions share scene timing. Reorder scenes, edit narration and minimums, zoom, undo/redo and seek matching completed renders. Estimated timing is identified. |
| Durable drafts | Save unfinished scripts/settings/scenes, reopen after a restart, and autosave subsequent changes. Revision conflicts stop autosave and offer Save a copy. New/Open/Edit copy preserve the current draft before replacing it; edits arriving during the save remain in the editor. |
| Audio-aware composition | Complete narration stays attached to its visual. Source clip audio is muted. A short visual clip freezes its final frame for the remaining scene; the measured receipt identifies that hold. |
| Render integrity | Imported source hashes and rendering choices are bound to each immutable job and checked before completion and credit capture. Source media cannot be supplied as an arbitrary server path or URL. |

**The output remains portrait 9:16, 1080×1920, 30 fps, with a 1–240-second final duration.** Natural narration uses the selected time as a maximum; Exact length fills it when the full voice fits. The two-second keyframe interval is an encoding setting, independent of the story's duration.

The workbench composes uploaded footage, existing illustrations, narration, captions and generated music/effects. **Kling/Runway-style video generation, 16:9 output, independently trimmed audio clips, live timeline composition playback and shared review links are planned capabilities.** Existing Model Connections power text/storyboard generation; adding a video-model name to a text connector does not implement video generation.

### Work from script to export

1. Open **Script**, set the title, language and 1–240-second maximum/target. Paste the complete narration or generate a draft with **AI Director**.
2. **Prepare scenes & quote**. Inspect the narration and timing guidance. Prepare again after editing scene content or media.
3. Open **Library → Import**, choose an image or video, select a scene and choose **Use in scene**. In **Scenes**, review framing, source start, subject and headline.
4. Use **Look**, **Sound** and **Captions** to set the treatment. Reorder the linked visual/narration clips in the timeline. Minimum scene duration is a planning constraint, not a destructive source trim.
5. **Save draft** once to create persistent workspace state and enable autosave. Reopen saved drafts from Library. New/Open/Edit copy stop if the current draft cannot be preserved.
6. Open **Export → Review**, inspect timing/audio/media warnings and the current server credit quote, then queue the render.
7. Watch the completed MP4. Timeline seeking uses measured starts only when the editor matches that render. Export MP4, SRT and scene JSON from the completed version.

Upload limits are 100 MiB per file, 500 visual assets per workspace, a maximum source-video length of 240 seconds, and bounded dimensions/codec support. Drafts are limited to 200 per workspace and 128 KiB per document. No media/draft deletion UI is included yet.

Upgrade in a stopped state after taking a backup. Startup adds the `studio_drafts` SQL table; existing project records keep their prior meaning. Imported media is stored beneath the active workspace in `STUDIO_STATE`. All gateway and render-worker instances must share the same durable state volume. The new table is included in the migration inventory and SQLite encrypted-backup round trip; a live PostgreSQL migration was not rerun for this release.

**Start:** use the Linux/Docker instructions under [Start locally](#start-locally). **Guide and prioritized plan:** [বাংলা Studio guide](docs/STUDIO_V27_GUIDE_BN.md). **API:** [v2.7 contracts](docs/API_V27.md). **Evidence and limitations:** [RELEASE.md](RELEASE.md), [validation/README.md](validation/README.md).

## Retained production foundation

Create a 1080 × 1920 video from one complete script, with a **chosen subject illustration, a short headline and captions for each narration scene**. The new renderer replaces the repeated full-paragraph/grid treatment with ten defined procedural illustrations. Subject and headline are visible when narration begins and remain visible through its final word.

Fresh Creator and dashboard projects start with **Natural narration**: choose a maximum of **1 to 240 seconds**, and finish after the complete voice track, scene tails and any manual scene minimums. **Exact length** remains available when the video must fill a selected duration. Existing projects retain their saved mode; API requests that omit the mode still use exact behavior for compatibility.

**v2.7 is a runnable private-pilot release.** The default setup uses SQLite, local media, offline narration, private file mail and sandbox credits. No provider key is needed to create and render a video locally. The cumulative package retains model connections, the outbound GPU bridge, personal/team workspaces, render accounting, account recovery, publishing adapters and encrypted SQLite backup/recovery. No public deployment or live social-account publishing is implied by this package.

## Style Library retained from v2.6

The Creator now includes a **630-recipe Style Library**, explicit per-scene color application, a production checklist and completed-video scene navigation. Recipes guide the existing illustrations; choosing a clay, glass or cinematic recipe does not generate that native geometry, material or lighting.

| Area | Working behavior |
| --- | --- |
| Style Library | Authenticated `/style-library` page; 15 families, text search, numeric lookup, pagination, real palette swatches and pinned source links. |
| Scene choices | Select a recipe beside narration. New selections use **Reference only**; **Apply palette colors** is a separate explicit mode. |
| Actual rendering | Palette mode applies a scene background and readable accent; colors reset to the project palette for other scenes. Narration and its subject/headline remain intact. |
| Direction review | Original recipe subject is visibly separated from current narration. Construction, surface, lighting and movement are reviewable source directions. |
| Production checks | Inspect preparation, estimated fit, visual choices, muted audio, caption precision and style scope before queuing. These checks do not produce a semantic quality score or add an approval checkbox. |
| Planning map | Jump directly to an editable scene; timing widths are labeled as estimates until a matching render provides measured timing. |
| Completed preview | Edited settings are compared with the selected completed video. Old video is clearly identified; editor scene links cannot seek an unrelated render merely because scene counts match. |
| Rendered chapters | Navigate the selected MP4 using its actual measured scene starts, independently of editor changes. |
| Durable evidence | Saved selection, canonical palette/provenance receipt and scene manifest agree before queue completion and credit capture. |
| Editing safeguards | Style choices survive preparation, scene reordering and Edit copy. Rebuilding a changed full script explicitly identifies recipe clearing. |

### Use the production workflow

1. Open **Video Creator**, choose Natural or Exact pacing and a target from **1 to 240 seconds**, then prepare the complete script.
2. Use the **Script → Direction → Look → Sound → Review** links to move around the studio. Review narration, subject and headline in each scene.
3. Expand a scene's **Style recipe**, browse or enter a recipe number, then review its directions next to your current narration. A new choice keeps the existing colors by default.
4. Select **Apply palette colors** when you want the recipe to color that illustration. Re-prepare and refresh the quote after changing choices.
5. Check the **Production checks** panel. Muted narration, fully muted output, estimated captions and possible timing overflow are stated directly. Listen to the actual output before publishing.
6. Queue the render. Use completed-video chapter buttons, inspect the receipt, and download the MP4, complete SRT and scene JSON. Editing a copy requires a new render to see those edits.

The catalog contains unmodified MIT-licensed data pinned to upstream revision `839fc738a85513fc7bd14fb36076029e3d6ac89f`; its original notice is in `style_library/LICENSE`. Native C++ programs, extraction scripts and preview films are not bundled. The installed read-only reference skill and this application data integration are separate from native rendering.

Guide and implementation checklist: [বাংলা studio plan](docs/STUDIO_V26_TODO_BN.md). API/receipt contract: [v2.6 API](docs/API_V26.md). Final measured results: [RELEASE.md](RELEASE.md).

## Visual direction retained from v2.5


| Area | Working behavior |
| --- | --- |
| Scene direction | Optional `visual_kind` and a headline of up to 72 characters travel with the scene from preparation through rendering and Edit copy. Batch generation preserves the planned subjects. |
| Supported subjects | Idea, workflow, model, voice, video, publishing, analytics, education, nature and neutral typography. These are local procedural illustrations. |
| Automatic suggestions | A limited English/Bangla keyword vocabulary suggests a subject. Automatic matches and unsupported-subject fallbacks are marked for review. An explicit storyboard choice takes priority. |
| Layout and motion | Separate headline, illustration and caption areas. Essential content stays visible; fade/slide/zoom choices affect secondary accents in the new illustrations. |
| Voice waveform | The voice illustration responds to actual per-frame narration PCM measurements. Added holds produce a flat waveform; it is not a generated speaking animation. |
| Caption gaps | Word highlighting uses absolute timestamp intervals, preserving pauses instead of accumulating only word durations. |
| Timing honesty | Offline/native timing is estimated, so requested karaoke becomes plain phrase captions. Provider timestamps retain their provenance. Whisper is transcription, not forced alignment. |
| Original wording | Captions retain the original script. Missing, invalid or mismatched recognized words cause an estimated fallback with warnings. Turning off burned captions still produces the complete downloadable SRT. |
| Completed review | `visual_sync` reports the rendered subject, headline, frame bounds, caption mode, timing source, phrase schedule and added-hold ratio. The queue checks this report against the rendered project. |
| Reference style | Reference colors may change the palette; they no longer replace a scene's subject or transition. |
| Existing 3D and credits | Explicit legacy cube/torus visuals still work when the semantic subject is Auto. A semantic override uses its selected illustration and avoids the legacy 3D surcharge. |

Automatic selection is a **reviewable keyword suggestion**, not a semantic accuracy score. A text-model connection may propose supported subject metadata; it does not turn this renderer into an arbitrary image/video generator. The package does not fetch licensed B-roll or generate photorealistic footage. Unsupported topics receive neutral typography until you choose a suitable supported treatment.

### Create and review a scene-directed video

1. Start the app, sign in and open **Creator**. Keep Natural narration for a maximum-length video, or choose Exact length when the full target must be filled.
2. Paste your script or generate one through the Director, then **Prepare**. Review both the estimated timing and each suggested visual subject. Preparation does not synthesize speech or call an image service.
3. Choose a subject and a short headline for each scene. Keep the complete spoken text in narration. Unknown topics can deliberately use Typography. Re-prepare after editing to refresh the visual and timing guidance.
4. Review the server credit quote and queue the render. One credit per scene applies; an active legacy 3D scene costs one additional credit. Editing the subject, headline, narration or timing invalidates the previous quote.
5. Watch the completed video, review its effective captions and timing-source report, and download the MP4, SRT and scene manifest. Automatic suggestions and timestamp provenance remain visible so you can decide whether a revised copy is needed.

The implementation plan and remaining work are recorded in [the visual/sync TODO in Bangla](docs/VISUAL_SYNC_TODO_BN.md). Field contracts and examples: [v2.5 API](docs/API_V25.md).

## Model connections and GPU bridge retained from v2.4

Connect a text model using its **API protocol, base URL, model ID and API key**, or run a compatible model on your own computer/GPU server and attach it through the **outbound GPU bridge**. The connected model powers the AI Director and batch script/storyboard generation. A portable worker, read-only setup checker, Kaggle notebook and Bangla/English setup guides are included.

| Area | Working behavior |
| --- | --- |
| Model Connections | Workspace connection screen at `/models`; custom API base, exact model ID, protocol, write-only API key, deadline and output settings. |
| Direct protocols | OpenAI-compatible Chat Completions, Anthropic Messages, Gemini Developer generateContent, and native Ollama chat. |
| Discovery and testing | Explicit model-list discovery and a separate actual Director storyboard test. Manual model IDs remain available when discovery is unsupported. Saving or opening a page makes no inference request. |
| Workspace route | One explicit Director connection; Creator and batch send its exact connection/route revisions. A changed or disabled route fails clearly. |
| Native models | Ollama, vLLM, llama.cpp and other supported text-chat endpoints. Runtime, model format, driver and memory compatibility remain operator choices. |
| GPU bridge | A worker on your GPU machine polls Studio over HTTPS and uses a fixed loopback model endpoint. No public notebook inference port is required. |
| Temporary sessions | Worker heartbeat, expiring/revocable connection-scoped token, bounded session duration and renewable job leases. Expired work is terminal; inference is not automatically repeated. |
| Keys and access | Encrypted workspace credentials and bridge payloads, hashed worker tokens, Owner/Admin configuration and Editor generation. No saved key is returned in API responses. |
| Network limits | Public HTTPS by default; local/private origins require an operator allowlist or bridge. No redirects or ambient proxies; DNS destinations are checked and pinned; request/response sizes and wall-clock time are bounded. |
| Provenance | Generated plans and render specs retain six safe model-source fields. They contain no credentials. Creator clears provenance after manual narration edits. This metadata is informational, not an authorization receipt. |
| Planning APIs | Strategy, Agent and campaign APIs can explicitly use the same connection snapshot. Their existing forms remain template-based. Approval is still required before Agent rendering/publishing drafts. |
| Portable setup | `scripts/gpu_bridge.py`, `scripts/model_doctor.py`, a clean Kaggle notebook, a downloadable source-only kit and guides. |

The implemented capability is **text generation for scripts and storyboards**. A provider with a different wire protocol needs an adapter or a compatible gateway. Image generation, video diffusion, remote TTS and transcription are separate capability integrations; adding their model IDs to a text-chat connection does not implement those APIs. Connecting a model on a GPU also does not move FFmpeg rendering onto that GPU.

### Connect a provider API

1. Start the Studio, sign in and open **Model Connections** from the dashboard.
2. As workspace Owner/Admin, choose **Direct API** and the correct protocol/preset. Enter the provider's API base URL and the exact chat-capable model ID.
3. Enter the API key. A blank key on an existing connection preserves its saved key; use the explicit removal control to clear it. Keys stay server-side after saving.
4. Save. Optionally discover models, then run **Test Director**. The test sends a real small text-generation request and can consume provider quota. A returned model list alone does not prove the model can generate valid storyboards.
5. Select the tested connection as the workspace Director route. In Creator or Batch Production, choose **Workspace text model** and generate.
6. Review/edit the script, select 1–240 seconds and render. Provider inference usage is separate from Studio's render credits. Errors and uncertain timeouts are shown without automatic resubmission.

Detailed setup: [Model Connections guide](docs/MODEL_CONNECTIONS.md). Request contracts: [v2.4 API](docs/API_V24.md).

### Connect your own GPU or Kaggle notebook

Run a supported local inference runtime first, then attach the bridge on the same machine. The worker needs only Python's standard library plus the included adapter module; the model runtime has its own dependencies and hardware requirements.

1. Run `python scripts/model_doctor.py` for read-only hardware/runtime inspection. It does not install or download a model.
2. Create a **GPU bridge** connection in Studio using the same adapter and exact model ID as your local runtime. Issue a worker token and store it as `STUDIO_GPU_TOKEN` in the GPU environment's secret storage.
3. Download the portable kit from **Model Connections**. Run its worker with your Studio HTTPS URL and local runtime URL. Keep any runtime credential separately in `LOCAL_MODEL_API_KEY`.
4. When the worker is online, run Test Director and select the route. Stop the worker and revoke its token when finished.

```bash
python scripts/gpu_bridge.py \
  --studio-url https://studio.example.com \
  --adapter openai \
  --local-base-url http://127.0.0.1:8000/v1 \
  --model "your-exact-served-model-id" \
  --device "my GPU server" \
  --session-seconds 3600
```

Replace the example address and model ID. The command reads the token from the environment; it never takes a secret as a command-line argument. Use the native Ollama adapter with the runtime root, usually `http://127.0.0.1:11434`. The one-hour worker setting is a local stop condition; it does not grant GPU time or override a hosting platform's session limits.

For Kaggle, attach the source-only ZIP as a private dataset, attach `STUDIO_GPU_TOKEN` through Kaggle Secrets and open [Kaggle-GPU-Bridge.ipynb](notebooks/Kaggle-GPU-Bridge.ipynb). The notebook starts with empty outputs and both startup flags disabled. Runtime/model installation and startup are deliberate operator steps. Internet and supported hardware must be available in that notebook session.

- [বাংলা GPU ও Kaggle নির্দেশিকা](docs/GPU_GUIDE_BN.md)
- [Local runtimes, GPU compatibility and SSH](docs/LOCAL_MODELS.md)
- [Kaggle setup and session recovery](docs/KAGGLE_BRIDGE.md)

### Connection limits and operations

Each workspace can hold up to 16 nondeleted connections. The API process admits two concurrent inference/discovery calls; this is a process-local gate, not a global multi-host quota. Each model call has a 10–120-second configured deadline, 128–8192 maximum output tokens, a 64 KiB text limit and a 512 KiB provider response limit. Batch production retains its 1–8 item limit; connected strategy/campaign planning is also limited to eight videos per request. Agent retains its seven-video limit.

Bridge tokens default to 24 hours and may be issued for 1–168 hours. They are reusable until expiry, revocation or rotation and are shown once. Editing a bridge connection invalidates the old token and outstanding work. A worker handles one inference at a time against one fixed local endpoint. A recovered poll or identical completion acknowledgment may be retried; actual inference is never automatically retried. A timeout can occur after compute was used, and already-sent work cannot be recalled.

Set a stable `MODEL_CONNECTION_KEY` before using connections in production, and share the same key across all API instances. Generate a Fernet key through your operator secret-management workflow. Development generates a private key file in `STUDIO_STATE` if the environment key is absent. Preserve the original key with database backups: replacing it does not re-encrypt old records. The existing encrypted SQLite backup includes a development key stored in the state volume; environment-managed keys must be supplied to the backup's explicit secrets input or retained separately. See [backup recovery](docs/BACKUP_RESTORE.md).

`MODEL_ALLOWED_ORIGINS` is an operator-only comma-separated list of exact origins, without URL paths. For example, a Studio and Ollama process on the same host can use `http://127.0.0.1:11434`. A browser's localhost, a container's localhost and a Kaggle notebook's localhost are different machines. Prefer the outbound bridge for remote or temporary GPU environments. Studio must be reachable over HTTPS from the worker.

On upgrade, stop all old processes and back up first. v2.4 adds `model_connections`, `model_routes` and `model_bridge_jobs`, preserving prior tables and projects. The SQLite-to-PostgreSQL helper now recognizes all 39 application tables. No credentials are embedded in the downloadable source/bridge kits.

## Narration pacing retained from v2.3

| Area | Working behavior |
| --- | --- |
| User duration | Integer seconds from 1 through 240; presets 15, 30, 60, 120, 180 and 240; custom values such as 17 or 137 seconds. |
| One complete script | Up to 12,000 characters, split at paragraph/sentence/word boundaries into at most 40 scenes of up to 300 characters. Narration is never silently truncated. |
| Preparation | Quantitative heuristic fit report, per-scene narration/minimum estimates, likely overflow and added visual hold before rendering. Preparation does not call a voice provider. |
| Measured fit | All narration is synthesized and measured before visual rendering. If it cannot fit, the job fails with an actionable duration message and releases its reserved credits. |
| Exact target | Integer frame allocation at 30 fps; scene minimums are respected and remaining frames extend visuals. The final MP4 is independently inspected before it becomes ready. |
| Natural narration | Default for fresh Creator/dashboard projects; completion after measured narration, 0.55-second scene tails and manual minima. No surplus target padding; the chosen 1–240 seconds is an upper limit. The output has a one-second minimum. |
| Measured timing | Completed projects report narration-audio length, added visual holds, unused target time and each scene's measured timing. Pauses already inside a synthesized voice clip count as narration audio, not added hold. |
| Continuous audio | Complete narration is assembled on a 48 kHz PCM timeline and encoded once, preventing per-scene AAC duration drift. |
| Readable scenes | A short headline occupies its own area; the complete narration appears in bounded phrase captions. Caption wrapping keeps Bengali combining characters together. |
| Creator and dashboard | Explicit pacing choice and estimated fit beside the render review. Configuration edits invalidate stale guidance and quotes. Edit copy preserves timing choices; legacy copies reset to Exact length. |
| Batch and planning | Batch production, Director, strategy, campaign and Agent rendering carry duration and pacing into the same queue. Director budgets account for the selected speaking speed. Failed batch jobs offer Edit copy. |
| Output manifest | Chosen duration/pacing, actual total frames, frame-aligned scene starts/ends, narration and added holds are exported. |

### Create a video of your chosen length

1. Start the app and sign in. Open **Creator** or **New reel** from the dashboard.
2. Fresh projects start with **Natural narration**. Keep it or select **Exact length**, then choose a preset or enter a whole number of seconds, from 1 to 240. **Four minutes is the maximum; shorter videos are supported.** Natural narration labels the input **Maximum video length**.
3. Paste a complete script and prepare its scenes. Review the heuristic narration/hold estimate. It uses text and speaking speed; actual voice timing is measured during synthesis.
4. Edit narration, subject, headline, transition accents and optional minimum durations. Review the automatic suggestion or choose a subject explicitly. The fit report considers the larger of narration plus its tail or the minimum for each scene. Natural mode respects these minima too.
5. Review the pacing summary and server credit quote, then generate. If measured speech cannot fit, edit a copy with a shorter script, revised scene minima or a larger valid duration. Retrying the same immutable job keeps the same timing choices.
6. Review the measured timing and download the completed MP4, SRT and scene manifest. Exact mode fills the selected duration. Natural mode leaves unused budget unrendered; it does not rewrite narration or change the selected speaking speed.

For API clients, send `target_seconds` and optionally `pacing_mode: "exact"` or `"natural"`. Omitting the mode retains exact behavior even though fresh UI projects choose Natural. Natural requires an explicit target. Omitting the target or sending `null` with the default mode retains legacy automatic timing, still capped at 240 seconds. No SQL schema migration is required for the v2.6 metadata. Current style contracts are in [docs/API_V26.md](docs/API_V26.md); the visual contract is in [docs/API_V25.md](docs/API_V25.md); [v2.3 pacing details](docs/API_V23.md) and [v2.2 script limits](docs/API_V22.md) describe the retained timing rules.

### Interpreting the pacing report

An **estimated** report is advisory. It is not a measured TTS preview and does not guarantee a script will fit. A suggested target is a whole-second estimate and is omitted when more than 240 seconds would be needed. In that case, edit the narration or scene minimums.

A **completed** report is based on the actual synthesized PCM audio and accepted video frames. `added_hold_seconds` is the extra silence appended after narration in scene slots; it excludes pauses already inside the voice clips. Natural pacing removes unused target padding, while retaining scene tails, frame rounding and any longer manual minima. A large manual minimum can therefore still produce a long hold.

Exact length remains the default for requests that omit the mode and legacy projects without one. New UI projects explicitly send Natural; existing saved modes are retained. Changing pacing mode or scene direction is a new immutable render specification, so a reused idempotency key with a different specification is rejected. Create an edited copy when changing a rendered or failed job.

### Duration and keyframe interval

Video duration is the whole story's length. The encoding keyframe interval controls compression and seeking inside that video. The renderer uses a maximum two-second GOP (60 frames at 30 fps), with additional keyframes at scene boundaries. A 240-second video still has frequent keyframes throughout it; it does not use a 240-second keyframe interval.

The studio's four-minute capacity is independent of a destination's upload limits. For example, the current Facebook Page Reels adapter checks its 3–90-second range and blocks a 240-second upload with a clear issue. It does not shorten or auto-publish the video. Publishing rules remain platform-specific.

## Publishing foundation retained from v2.1

| Area | Working behavior |
| --- | --- |
| YouTube | Resumable upload protocol; explicit private, unlisted or public audience; children/synthetic-media disclosures; current-channel check before upload; processing and actual-audience readback. |
| Facebook Reels | Official Page upload, direct byte streaming, publish request and publication-status confirmation. Pages are public destinations. |
| Instagram Reels | Professional account linked to a Page; Facebook Login for Business; direct resumable upload, container polling, one-time publish and subsequent permalink lookup. |
| LinkedIn video | Authenticated member destination, multipart video upload/finalization, processing and Posts API acceptance; Public or Connections visibility. |
| Connections | Official account discovery, encrypted Page credentials, connection generations and serialized refresh where a supported refresh grant is available. |
| Release approval | Per-platform metadata and audience; explicit owner/admin approval bound to destination, connection generation, video SHA-256 and settings. |
| Delivery queue | Idempotent multi-platform submission, configurable concurrency, scheduling, durable encrypted checkpoints, renewable leases, fencing and read-only retry backoff. |
| Drafts and history | Revision-checked draft editing, fresh approval for safe retries, cancellation before dispatch, provider details and post links. |
| Recovery | Authenticated encrypted stopped-state SQLite archive with SHA-256 manifest, media and keys; restoration into a new/empty directory. |
| Deployment | Caddy HTTPS reference profile, narrow proxy trust and documented managed PostgreSQL/TLS pilot setup. |

The adapter protocol tests and a complete local rehearsal use controlled provider responses. They validate actual code paths and media streaming, **not live platform eligibility or publication**. TikTok and X retain OAuth connectors and drafts; their upload adapters are not implemented in this version.

### Retained account and team foundation

| Area | Working behavior |
| --- | --- |
| Account security | Email verification, forgot/reset password, authenticated password change, one-use expiring links, all-session revocation and persistent rate limits. |
| Account mail | Encrypted transactional outbox, private development mailbox, certificate-validated SMTP adapter, leased delivery and bounded retries. |
| Team workspaces | Create/select teams, invite by email with a manually shared link, accept with a verified matching account, manage roles and revoke access. |
| Authorization | Owner/Admin/Editor/Viewer permissions checked on the server; session and membership checked again inside mutation transactions. |
| Shared credits | Every workspace owned by an account uses that account's existing credits and aggregate active-render limit. Creating teams grants no extra allowance. |
| Diagnostics | Local database, state, renderer and worker checks; explicit SMTP, Stripe-test and S3 read probes; OAuth configuration inventory; timestamped history and stale results. |
| Deployment policy | Explicit production startup guard for HTTPS, secure cookies, verified accounts, SMTP/TLS, shared encryption key and PostgreSQL/TLS configuration. |
| Dashboard | Workspace switcher, role-aware controls, account settings, team management and administrator diagnostics. |
| Activity history | Recent successful operational events with actor/workspace identifiers, excluding tokens, credentials and request bodies. |
| Migration | Additive SQLite upgrade and a checked SQLite-to-PostgreSQL helper that understands the known v1.8–v2.4 schemas. |

The cumulative package retains the creator, reference-style analysis, timeline controls, procedural 3D visuals, batch production, AI Director, agent approvals, campaigns, brands, calendar, publishing drafts, analytics, queue, billing adapters and asset archive foundation from v1.9. Their existing provider and pilot limitations still apply.

## Start locally

Use Linux, Python 3.12+, FFmpeg with `libx264`, `libass`, `drawtext`, eSpeak or FFmpeg's English `flite` filter, and suitable fonts. Docker installs the system dependencies.

```bash
sudo apt-get update
sudo apt-get install -y ffmpeg espeak fonts-dejavu-core fonts-noto-core libglib2.0-0
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
export STUDIO_STATE="$PWD/state"
export PUBLIC_ORIGIN="http://127.0.0.1:8000"
export STUDIO_TIMEZONE="Asia/Dhaka"
export MAIL_MODE=file
python gateway.py
```

Open **http://127.0.0.1:8000**, create an account with a 12–128 character password, then open **Script** in the Studio workbench. Select 1–240 seconds, enter one complete script, review the prepared scenes and server credit quote, and submit. The full Creator at `/creator` also offers manual scene and voice controls, MP4 preview/download, SRT captions and scene JSON. Each new billing owner receives 30 starter credits once.

The gateway starts one render worker and one mail-delivery thread by default. `python app.py` starts the same application. Exported variables control Python; it does **not** automatically read `.env`. Use the exact configured origin: `localhost` and `127.0.0.1` are different origins.

### Development email verification

File mail is real generated account mail delivered privately to disk. It does not reach an external inbox. After registration or **Account security → Request verification link**, the operator can open the newest JSON message under `STUDIO_STATE/mail-outbox/` and use the URL in its `text` field. These files contain secrets and are never served by the gateway.

The page asks for confirmation before consuming a verification link. Verification links last 24 hours; reset links last 30 minutes. Only the latest link for each purpose works. A reset changes the password, verifies the proven email and signs out every session. An authenticated password change also signs out every session.

Development permits an unverified account to use its personal workspace. **Accepting a team invitation always requires verified email**, even in development. Set `REQUIRE_EMAIL_VERIFICATION=1` to require verification before accessing workspace data or APIs. Production mode enforces that setting.

See [docs/ACCOUNT_SECURITY.md](docs/ACCOUNT_SECURITY.md) for SMTP setup, encrypted mail, token expiry, session races and retry semantics.

### Docker development profiles

```bash
cp .env.example .env
docker compose up --build
```

The local profile uses SQLite and shared local state. For two workers on the same Docker host:

```bash
docker compose up -d --build --scale worker=2
```

For PostgreSQL, set a strong URL-safe `POSTGRES_PASSWORD` in `.env`:

```bash
docker compose -f compose.cloud.yaml up --build --scale worker=2
```

Both root Compose profiles are **development profiles**, bind the HTTP port to loopback, use a shared named volume on one host, and default to live publishing disabled. An operator can explicitly enable the configured adapters. The PostgreSQL profile uses an internal non-TLS connection. Production mode rejects that remote-host configuration until certificate-validated PostgreSQL TLS is configured. The separate [hosted pilot profile](docs/HOSTED_PILOT.md) uses Caddy and external managed PostgreSQL with `sslmode=verify-full`. Containers and hosted TLS have not been executed during release validation.

## Work with a team

1. Open **Team & workspaces** and create a team. Your personal workspace remains available.
2. Choose the team in the dashboard workspace selector.
3. Enter a teammate's email and role, then create an invitation link. Share the link yourself; the application does not send invitation email automatically.
4. The invited person signs in with that same email, verifies it and explicitly accepts the link.
5. Owners or authorized admins can change roles, revoke invitations and remove members.

| Capability | Owner | Admin | Editor | Viewer |
| --- | :---: | :---: | :---: | :---: |
| View projects and download completed outputs | Yes | Yes | Yes | Yes |
| Create content, render, cancel/retry renders and prepare drafts | Yes | Yes | Yes | — |
| Submit/schedule publishing and manage social connections | Yes | Yes | — | — |
| Manage Editor/Viewer membership | Yes | Yes | — | — |
| Grant/manage Admin roles | Yes | — | — | — |
| Change billing or view the billing ledger | Yes | — | — | — |

The workspace Owner is fixed. An Admin cannot promote themselves or another person to Owner/Admin. Personal workspaces cannot have other members. Invitations expire after seven days, are single-use, and are stored as hashes; an invitation link is returned only when created. Removing or demoting an inviter invalidates their pending invitations.

The account's server-administrator allowlist is separate from workspace roles. A workspace Admin cannot inspect all accounts or run deployment diagnostics unless separately allowlisted by the operator.

Workspace selection is stored per session. Pages bind their API calls to the workspace they initially opened; a stale tab cannot silently create content in a different selected workspace. Direct API clients must include `X-Workspace-ID` on team mutations. Removed members receive an access error and can explicitly switch to another available workspace.

Details: [docs/WORKSPACES.md](docs/WORKSPACES.md), [docs/API_V2.md](docs/API_V2.md).

## Rendering, billing and queue behavior

Output is 1080 × 1920, 30 fps H.264/AAC MP4 with complete narration, defined procedural illustrations, secondary transition accents, music/effects, captions and SRT. The rendering smoke test generates actual media. Procedural 3D remains a CPU-rendered cube/torus layer; it is not a full arbitrary 3D scene editor. The renderer uses 48 kHz PCM and one shared frame clock for scene bounds, caption offsets and waveform measurements, then encodes the final audio once.

| Plan | Credit allowance | Maximum queued + rendering jobs across the owner's workspaces |
| --- | ---: | ---: |
| Free | 30 once | 2 |
| Creator | 300 per monthly period | 4 |
| Pro | 1,200 per monthly period | 8 |
| Agency | 5,000 per monthly period | 16 |

Cost is **one credit per scene plus one additional credit per active legacy 3D scene**. A cube/torus is active only when `visual` selects it and `visual_kind` is Auto or absent. An explicit semantic illustration overrides that geometry and is charged as a standard scene. Quotes and quota checks are server-side. Enqueue reserves credits; accepted success captures once; failure or cancellation releases the reservation. Explicit retries reserve again. These credits are product allowances, not measured CPU/GPU seconds or a currency.

All teams owned by one user share that user's balance and quota. A member's own personal credits are not spent when they render in someone else's team. Non-owners see the shared balance required to plan work but do not receive the owner's ledger, payment identifiers or billing controls.

The durable queue supports account/workspace-scoped idempotency, atomic batches, renewable leases, stale-worker fencing and cancellation. Independent workers each render one job at a time. The default render processing timeout is 1,800 seconds of worker wall-clock time. It is separate from the maximum video length of 240 seconds. The obsolete `MAX_TIMELINE_SECONDS` environment setting cannot raise the hard four-minute video limit. Start workers separately when needed:

```bash
# API terminal
LOCAL_RENDER_WORKERS=0 python gateway.py

# Other terminals, using the same state and database settings
python render_worker.py
```

`BILLING_MODE=sandbox` uses simulated allowances and collects no money. A simulated paid-plan grant is limited to once per plan per UTC calendar month. `BILLING_MODE=stripe_test` enables configured Stripe test Checkout/portal/webhooks; live keys and live events are rejected. `BILLING_MODE=disabled` disables billing actions while retaining render accounting. No live subscription prices or revenue are invented. See [docs/BILLING.md](docs/BILLING.md).

## Publish a reel

1. Render a video and keep its source available in the shared state volume.
2. An operator configures provider application credentials, `SOCIAL_TOKEN_KEY`, authorized redirect URIs and the required product/access permissions. Set `META_API_VERSION` and `LINKEDIN_API_VERSION` explicitly for the selected APIs. See `.env.example` and the provider guides below.
3. An Owner/Admin opens **Connections**, signs in through the official provider, then chooses **Discover destinations**. The app reads eligible channels, Pages or the authenticated profile; no post is created by discovery. Destination records expire after seven days and must be rediscovered.
4. Open **Publishing**, choose the rendered video and platforms, select each destination, and enter its title, description and hashtags. Make the audience and disclosure choices explicitly. Editors can save drafts.
5. Run **Check video and destinations**. This checks actual MP4 measurements and cached destination records without contacting a provider. It shows each normalized caption and any blocking issue.
6. The Owner/Admin reviews the selected audience and content, checks the approval box, and queues or schedules. The operator must have set `ENABLE_LIVE_PUBLISH=1`; the default is `0`. Scheduled times are converted from the displayed browser timezone to an absolute timestamp, with a 90-day scheduling horizon.
7. Follow **Publishing history**. Upload acknowledgment stays `processing`. A result can become `published`, `uploaded_private`, `failed`, or `review`, depending on the provider evidence. A returned/derived post URL is not a browser visibility test.

| Provider | Supported destination and confirmation |
| --- | --- |
| YouTube | The current OAuth channel must match the approved channel before writing. Processing and actual privacy are read back. Private results have a separate status. |
| Facebook | A discovered Page with content-management rights. Publication phase must confirm publishing. Its link is derived from the confirmed video ID. |
| Instagram | A discovered professional account linked to a Page. The media ID is saved before permalink retrieval, avoiding a second publish after a read failure. |
| LinkedIn | The signed-in member only. A successful Posts response confirms acceptance and supplies the post URN. Public visibility is not read back; organization publishing is outside this release. |
| TikTok / X | Official OAuth connection and draft preparation only. Approval/dispatch is blocked because upload adapters are pending. |

Publication is concurrent independent jobs, not an atomic transaction across platforms. One provider can succeed while another needs review. Each provider's own account, quota, content, copyright and processing decisions still apply.

The worker checks approval, role and destination again when claiming a job and before every external write. It copies the approved video to a private snapshot, verifies its SHA-256, and uses that snapshot for encoding/upload. Normalization scales and pads to portrait 1080×1920, 30 fps H.264/AAC; it does not crop or shorten the video. Actual normalized media is checked again before upload.

Read-only processing checks retry with bounded backoff. A failure after a possible provider write enters **Review** instead of blindly repeating the upload. A preparation failure with no external write can be retried only after fresh approval. Upload sessions are streamed, but automatic byte-level resume after interruption is not implemented. Inspect the remote account before creating a replacement for a Review job. Cancel only stops an undispatched local job; it never deletes an existing remote post.

OAuth refresh is supported only when the provider and granted token supply a valid refresh grant. Expired Meta/Page credentials, revoked grants and unsupported refresh access require reconnection. The app never promises an indefinitely valid connection.

Provider setup: [YouTube](docs/YOUTUBE_PUBLISHING.md), [Meta](docs/META_PUBLISHING.md), [LinkedIn](docs/LINKEDIN_PUBLISHING.md). API and delivery semantics: [docs/API_V21.md](docs/API_V21.md).

## Connection diagnostics and production settings

Set `ADMIN_USER_IDS` to the exact account ID returned by `/auth/me`, then restart. Open **Operations → Connection diagnostics**. The console reports what was actually checked:

- Database: a real read query.
- State storage: a temporary private write/read/remove on this process's state volume.
- Renderer: FFmpeg/FFprobe capabilities and local voice support.
- Workers: recent registered heartbeats.
- Mail: configuration, or an explicitly requested TLS/authentication/NOOP probe. A pass is not proof of inbox delivery.
- Stripe: explicitly requested test-account and configured-price reads. A pass is not a payment/webhook test.
- S3: explicitly requested `HeadBucket`. A pass is not proof of object uploads, archive restoration or encryption policy.
- OAuth: configuration presence only. App approval, granted scopes, current token usability and uploading are not verified.
- Production configuration: required settings and deployment gaps.

Opening diagnostics makes no provider requests. **Run check** or **Run all checks** explicitly requests the supported read probes. Results are redacted, timestamped and expire or become stale after configuration changes. They never mark the whole product as end-to-end production verified.

The CLI is useful without starting any services:

```bash
python scripts/doctor.py
# Explicitly permit configured provider read probes:
python scripts/doctor.py --network
```

Production startup requires `STUDIO_ENV=production`, HTTPS `PUBLIC_ORIGIN`, `SECURE_COOKIE=1`, `REQUIRE_EMAIL_VERIFICATION=1`, a valid shared `STUDIO_SECRET_KEY`, SMTP with TLS, PostgreSQL, and remote PostgreSQL `sslmode=verify-full`. Sandbox billing is rejected. Configure these through your deployment's secret management and TLS reverse proxy; see [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md). The package itself does not provision HTTPS, a domain, a database service or secret storage.

## Storage and upgrade

SQLite is supported for one host. PostgreSQL plus a common read/write state volume supports replicated processes. S3 archiving is optional and private; completed local files remain available. Authenticated fallback downloads can issue a short-lived presigned URL when an archived asset is needed. S3 does not replace the shared working volume for renderers or publishers.

Install optional database/object-store dependencies with:

```bash
python -m pip install -r requirements-cloud.txt
```

For an existing v1.9–v2.5 installation, stop every gateway, renderer, publisher and mail worker; back up the database, complete state volume and keys; then run this release against the original state. Existing IDs, media and passwords are preserved. v2.6 keeps the 39-table v2.4 schema and adds optional style selection and presentation fields inside project/job JSON; earlier required table upgrades remain additive. Accounts upgrading from v1.9 begin unverified and acquire a private personal workspace without copying files. Keep publishing disabled during upgrade. Old unapproved/uncertain publishing jobs are held for review; old drafts need current destination and audience approval. Existing Instagram-only connections must reconnect using the supported Facebook Login for Business flow, and all publishing destinations must be discovered.

For SQLite → PostgreSQL, the migration helper defaults to a read-only dry-run, refuses nonempty destinations, and copies recognized records in one transaction. Preserve media and encryption keys separately. See [docs/MIGRATION.md](docs/MIGRATION.md) and [docs/UPGRADE_V2.md](docs/UPGRADE_V2.md).

### Encrypted backup and recovery

`scripts/backup_studio.py` creates a bounded encrypted archive only after the operator acknowledges that every writer is stopped. It covers the SQLite database and its sidecars, complete local state/media, local encryption keys and an optional explicit secrets map. `scripts/restore_studio.py` checks authentication, paths, hashes and SQLite consistency, and restores privately into a new or empty directory. Preserve the independent backup key outside the archive. [Backup/recovery instructions](docs/BACKUP_RESTORE.md).

A full-app recovery rehearsal verified original login, email-verification state, team roles, credits/reservations, queued job cancellation/refund and a real video range download. **Automated PostgreSQL backup/restore is not implemented.** The guide documents a separate stopped `pg_dump` + matched media/key workflow; that operational workflow remains to be tested on the target deployment.

## Validation and evidence

```bash
python -m unittest discover -v
python scripts/verify_style_library.py --output ./style-library-check
# Retained v2.5 presentation rehearsal:
python scripts/verify_visual_sync.py --output ./visual-sync-check
# Retained exact/natural pacing and four-minute media regression:
python scripts/verify_pacing.py --output ./pacing-check
# Retained v2.2 exact-duration regression:
python scripts/verify_custom_duration.py --output ./duration-check
# Optional legacy automatic-timing/concurrent-worker regression:
python scripts/smoke_render.py --output ./smoke-output
# Controlled provider responses; no real social posts:
python scripts/publishing_pilot.py --output ./publishing-pilot.json
```

Current results, measured media values and exact test counts belong in [RELEASE.md](RELEASE.md) and the packaged `validation/` receipts. The v2.6 tests also cover all 630 recipes, strict selection and palette receipts, workspace-scoped catalog reads, stale UI responses, muted-audio checks and edited-preview binding. Retained tests cover subject/headline preservation, legacy 3D precedence and billing, caption gaps and original-word retention, report consistency, safe visual areas and actual encoded frames. JavaScript tests use controlled DOM/network doubles; they are not rendered-browser tests.

`scripts/verify_visual_sync.py` runs the authenticated local API and real worker, creates same-script Natural/Exact controls plus an authored storyboard, downloads the actual MP4/SRT/manifests and checks frame counts, media profiles, subtitle wording, report consistency and boundary-frame contrast. Optional `--baseline-natural` and `--baseline-exact` MP4 paths also compare decoded audio with an existing compatible baseline. A pixel-contrast gate shows that artwork is visible; it does not prove the subject is appropriate. Audio signal measurements and byte comparisons are not a human listening assessment.

The retained model-connection suites exercise loopback HTTP for all four protocols, workspace roles/revisions, encrypted storage, bridge leases, credential separation and the real portable worker. They use controlled provider responses, not a real model/GPU. Previous visual media results are archived in [docs/RELEASE_V25.md](docs/RELEASE_V25.md), and model-connection results in [docs/RELEASE_V24.md](docs/RELEASE_V24.md). Its protocol rehearsal remains available as `python scripts/verify_model_connections.py --output ./model-acceptance`.

The optional `scripts/check_postgres_v24.py` is a developer rehearsal for the expanded 39-table schema and model-bridge behavior. It requires an extracted v2.3 source tree supplied with `--legacy-source /path/to/v2.3`, plus the cloud requirements and disposable PostgreSQL binaries (or `pgserver==0.1.4`). It is not part of runtime startup. Current evidence is in `validation/`; prior v2.3 pacing/four-minute media receipts and older deployment/publishing evidence are preserved in explicitly named historical subfolders. Historical PostgreSQL scripts retain their release-specific expectations; use the v2.4 helper for this source version.

## Remaining integration limits

- SMTP, Stripe and S3 adapters have tests and explicit diagnostic paths. No user credentials were supplied, so real provider delivery, payments, storage writes/restoration and webhooks were not exercised for this release.
- YouTube, Facebook Page Reels, Instagram professional Reels and LinkedIn member uploads have real adapters and simulated-provider validation. App review, correct access grants, current API versions and explicitly authorized live account testing are still required. TikTok/X upload adapters are pending.
- Live publishing is off by default. Agent actions require approval to render and create drafts for later publication; creating a render does not publish it.
- AI Director and batch can use the explicit workspace text-model route, an explicitly selected configured server OpenAI default, or offline templates. These are separate choices with no silent fallback. Real provider credentials and a real GPU were not supplied for this release's protocol tests. Optional online voice providers/Whisper require separate dependencies and access. Native HyperFrames execution remains an integration boundary.
- The 630 recipes are style reference data. Only explicitly selected palette colors apply to current illustrations; native recipe geometry/materials/lighting/motion remain unimplemented. The ten procedural subjects cover a bounded visual vocabulary. Automatic keyword choices, model-authored subjects and timestamps still need editorial review. Real forced alignment, independently measured English/Bangla word-timing accuracy, licensed B-roll retrieval, user asset matching and connected image/video generation are separate future integrations. A valid `visual_sync` report proves internal consistency, not semantic correctness or professional voice quality.
- Strong CSP without legacy inline scripts, MFA/SSO, independently audited tenant isolation, OS-level renderer sandboxing, PostgreSQL backup recovery, hosted monitoring and real SaaS commerce remain follow-up work.

No external messages, social posts, live charges or cloud deployments are performed by the supplied validation scripts.
